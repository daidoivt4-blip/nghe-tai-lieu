"""Trích xuất nội dung từ Word (.docx), PDF (kể cả bản scan qua OCR), EPUB, TXT, HTML."""
from __future__ import annotations

import io
import os
import re
import shutil
import statistics
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Callable
from xml.etree import ElementTree as ET

from .textproc import normalize_text

Progress = Callable[[float, str], None]


class ExtractError(Exception):
    pass


def _noop(_p: float, _m: str) -> None:
    pass


# ----------------------------------------------------------------------------- DOCX
def extract_docx(data: bytes, progress: Progress = _noop) -> list[dict]:
    import docx
    from docx.oxml.ns import qn

    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise ExtractError("Không mở được file Word. File có thể bị hỏng hoặc có mật khẩu.") from e

    blocks: list[dict] = []
    body = d.element.body
    children = list(body.iterchildren())
    total = max(1, len(children))

    def run_text(p_el) -> str:
        texts = []
        for node in p_el.iter():
            if node.tag == qn("w:t") and node.text:
                texts.append(node.text)
            elif node.tag in (qn("w:tab"),):
                texts.append(" ")
            elif node.tag in (qn("w:br"), qn("w:cr")):
                texts.append("\n")
        return "".join(texts).strip()

    def para_info(p_el) -> dict | None:
        text = run_text(p_el)
        if not text:
            return None
        kind, level = "p", 0
        ppr = p_el.find(qn("w:pPr"))
        style_id = ""
        if ppr is not None:
            ps = ppr.find(qn("w:pStyle"))
            if ps is not None:
                style_id = (ps.get(qn("w:val")) or "")
            ol = ppr.find(qn("w:outlineLvl"))
            if ol is not None:
                try:
                    lv = int(ol.get(qn("w:val")))
                    if lv < 9:
                        kind, level = "h", lv + 1
                except (TypeError, ValueError):
                    pass
        if kind == "p" and style_id:
            name = style_names.get(style_id, style_id).lower()
            m = re.search(r"(heading|tiêu đề|title|đề mục)\s*(\d)?", name)
            if m or name.startswith("title"):
                kind = "h"
                level = int(m.group(2)) if (m and m.group(2)) else 1
        if kind == "p" and len(text) < 120 and not text.endswith((".", ",", ";", ":")):
            # đoạn ngắn toàn chữ in đậm, không dấu chấm -> coi như tiêu đề phụ
            runs = p_el.findall(qn("w:r"))
            run_texts = [r for r in runs if "".join(t.text or "" for t in r.iter(qn("w:t"))).strip()]
            if run_texts and all(
                (r.find(qn("w:rPr")) is not None and r.find(qn("w:rPr")).find(qn("w:b")) is not None
                 and r.find(qn("w:rPr")).find(qn("w:b")).get(qn("w:val")) not in ("0", "false"))
                for r in run_texts
            ):
                kind, level = "h", 3
        return {"text": text, "kind": kind, "level": level}

    style_names: dict[str, str] = {}
    try:
        for st in d.styles:
            try:
                style_names[st.style_id] = st.name or st.style_id
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass

    for idx, el in enumerate(children):
        if el.tag == qn("w:p"):
            info = para_info(el)
            if info:
                blocks.append(info)
        elif el.tag == qn("w:tbl"):
            for tr in el.iter(qn("w:tr")):
                cells = []
                for tc in tr.iter(qn("w:tc")):
                    parts = []
                    for p in tc.iter(qn("w:p")):
                        t = re.sub(r"\s*\n\s*", " ", run_text(p)).strip()
                        if not t:
                            continue
                        if parts and not parts[-1].endswith((".", "!", "?", ":", ";", ",")):
                            parts[-1] += "."
                        parts.append(t)
                    t = " ".join(parts).strip()
                    if t and (not cells or cells[-1] != t):
                        cells.append(t)
                if cells:
                    row = ", ".join(cells)
                    if not row.endswith((".", "!", "?")):
                        row += "."
                    blocks.append({"text": row, "kind": "p"})
        elif el.tag == qn("w:sdt"):
            for p in el.iter(qn("w:p")):
                info = para_info(p)
                if info:
                    blocks.append(info)
        if idx % 200 == 0:
            progress(idx / total, "Đang đọc file Word...")
    return blocks


# ----------------------------------------------------------------------------- PDF
_PAGE_NUM = re.compile(r"^\s*(?:trang|page|-|–)?\s*\d{1,4}\s*(?:/\s*\d{1,4})?\s*(?:-|–)?\s*$", re.I)
_TOC_DOT_LINE = re.compile(r"^(?:.{2,140}?)(?:\s*[.·…_]\s*){4,}\d{1,4}\s*$")
_FOOTNOTE_START = re.compile(
    r"^\s*(?:\(\d{1,3}\)|\[\d{1,3}\]|[¹²³⁴⁵⁶⁷⁸⁹⁰]{1,3}|[*†‡]{1,3}"
    r"|\d{1,3}\s*[.)]\s*(?:Xem|Sđd|Tlđd|Nxb|Dẫn theo|Nguồn|Đảng Cộng sản|Hồ Chí Minh|C\.?\s*Mác|V\.?\s*I\.?\s*Lênin|Văn kiện)"
    r"|\d{1,2}\s+(?:Xem|Sđd|Tlđd|Dẫn theo|Nguồn)\b)",
    re.I,
)
_INLINE_HEADING_LINE = re.compile(
    r"^(?:(?:chương|phần|mục|tiểu mục|bài|câu|điều|chuyên đề|chủ đề|quyển|tập|chapter|part|lesson)\s+"
    r"(?:[0-9]{1,4}[a-z]?|[ivxlc]{1,6}|thứ\s+\S+|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười)\b"
    r"|[IVX]{1,5}\s*[.:\-–—)]\s+[A-ZÀÁẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬĐÈÉẺẼẸÊẾỀỂỄỆÌÍỈĨỊÒÓỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÙÚỦŨỤƯỨỪỬỮỰỲÝỶỸỴ]{2,})",
    re.I,
)


def _norm_key(s: str) -> str:
    return re.sub(r"\d+", "#", s.strip().lower())


def _tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def _ocr_page(png: bytes, lang: str, timeout: int = 85) -> str:
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(png)
        path = f.name
    try:
        for psm, tmo in (("3", timeout), ("6", 45)):
            try:
                out = subprocess.run(
                    ["tesseract", path, "stdout", "-l", lang, "--psm", psm],
                    capture_output=True, timeout=tmo,
                )
                return out.stdout.decode("utf-8", errors="ignore")
            except subprocess.TimeoutExpired:
                continue
            except Exception:  # noqa: BLE001
                return ""
        # Nếu 1 trang ảnh quá nhiễu / sơ đồ phức tạp làm OCR quá giờ -> bỏ qua riêng trang đó, tuyệt đối không làm hỏng cả cuốn sách 800 trang!
        return ""
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _render_pdf_ocr_png(page, target_dpi: int = 200, max_side: int = 2200) -> bytes:
    """Render trang PDF sang ảnh xám gọn nét (giới hạn cạnh lớn nhất <= 2200px cho mọi khổ trang để không tràn RAM 512MB hoặc treo OCR)."""
    import pymupdf

    rect = page.rect
    longest_pt = max(1.0, float(rect.width), float(rect.height))
    scale = min(float(target_dpi) / 72.0, float(max_side) / longest_pt)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
    try:
        return pix.tobytes("png")
    finally:
        del pix


def _ocr_text_to_blocks(text: str) -> list[dict]:
    blocks = []
    for para in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
        if not lines:
            continue
        joined = ""
        for ln in lines:
            if joined.endswith("-") and ln[:1].islower():
                joined = joined[:-1] + ln
            else:
                joined = (joined + " " + ln) if joined else ln
        blocks.append({"text": joined, "kind": "p"})
    return blocks


def extract_pdf(data: bytes, progress: Progress = _noop) -> list[dict]:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # noqa: BLE001
        raise ExtractError("Không mở được file PDF. File có thể bị hỏng.") from e
    if doc.needs_pass:
        raise ExtractError("File PDF có mật khẩu, hãy gỡ mật khẩu rồi tải lên lại.")

    n = doc.page_count
    if n == 0:
        raise ExtractError("File PDF không có trang nào.")

    # ---- Bước 1: lấy dòng chữ kèm cỡ chữ, vị trí cho từng trang
    pages: list[list[dict]] = []  # mỗi trang: list block {lines:[(text,size,bold)], y0, y1, x0}
    size_counter: Counter = Counter()
    scanned_pages: list[int] = []
    for pno in range(n):
        page = doc[pno]
        h = page.rect.height or 1
        d = page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_DEHYPHENATE)
        pblocks = []
        char_count = 0
        for b in d.get("blocks", []):
            if b.get("type") != 0:
                continue
            lines = []
            for ln in b.get("lines", []):
                spans = ln.get("spans", [])
                text = "".join(s.get("text", "") for s in spans)
                if not text.strip():
                    continue
                sizes = [round(s.get("size", 0), 1) for s in spans if s.get("text", "").strip()]
                size = max(sizes) if sizes else 0
                bold = all((s.get("flags", 0) & 16) or "bold" in s.get("font", "").lower()
                           for s in spans if s.get("text", "").strip())
                lines.append({"text": text, "size": size, "bold": bold, "x0": ln["bbox"][0], "x1": ln["bbox"][2]})
                size_counter[size] += len(text)
                char_count += len(text.strip())
            if lines:
                x0, y0, x1, y1 = b["bbox"]
                pblocks.append({"lines": lines, "y0": y0 / h, "y1": y1 / h, "x0": x0})
        if char_count < 25 and page.get_images(full=False):
            scanned_pages.append(pno)
        pages.append(pblocks)
        if pno % 20 == 0:
            progress(0.4 * pno / n, f"Đang đọc trang {pno + 1}/{n}...")

    # ---- Bước 2: OCR cho trang scan
    # Chỉ nhận dạng chữ khi tài liệu THẬT SỰ là bản scan. Vài trang ảnh lẻ (bìa, ảnh minh hoạ) trong
    # sách có chữ thật thì bỏ qua — OCR rất chậm trên máy chủ yếu mà không thêm nội dung đáng nghe.
    total_chars = sum(size_counter.values())
    if scanned_pages and len(scanned_pages) < max(3, n * 0.2) and total_chars > 2000:
        scanned_pages = []
    ocr_blocks: dict[int, list[dict]] = {}
    if scanned_pages:
        if not _tesseract_available():
            if len(scanned_pages) >= n * 0.5:
                raise ExtractError(
                    "Đây là PDF dạng ảnh scan nhưng máy chủ chưa có bộ nhận dạng chữ (OCR)."
                )
        else:
            done = 0
            progress(0.4, f"Đây là bản scan: đang nhận dạng chữ {len(scanned_pages)} trang (có thể mất khá lâu)...")
            default_workers = "1" if (os.environ.get("RENDER") or os.environ.get("LOW_MEM")) else "2"
            workers = max(1, int(os.environ.get("OCR_WORKERS", default_workers)))
            # render tuần tự (pymupdf không an toàn đa luồng), giới hạn kích thước ảnh để không tràn RAM & không bao giờ treo trang lẻ
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for start in range(0, len(scanned_pages), workers * 2):
                    futures = []
                    for pno in scanned_pages[start:start + workers * 2]:
                        png_bytes = _render_pdf_ocr_png(doc[pno])
                        futures.append(ex.submit(lambda p=pno, b=png_bytes: (p, _ocr_page(b, "vie+eng"))))
                    for fut in futures:
                        pno, text = fut.result()
                        ocr_blocks[pno] = _ocr_text_to_blocks(normalize_text(text))
                        done += 1
                        progress(0.4 + 0.55 * done / len(scanned_pages),
                             f"Đang nhận dạng chữ trang scan {done}/{len(scanned_pages)}...")

    # ---- Bước 3: tìm header/footer lặp lại
    progress(0.96, "Đang làm sạch và ghép đoạn văn...")
    body_size = size_counter.most_common(1)[0][0] if size_counter else 11
    edge_keys: Counter = Counter()
    for pblocks in pages:
        seen = set()
        for b in pblocks:
            if b["y0"] < 0.09 or b["y1"] > 0.91:
                key = _norm_key(" ".join(l["text"] for l in b["lines"]))
                if key and key not in seen:
                    seen.add(key)
                    edge_keys[key] += 1
    repeat_threshold = max(3, int(n * 0.3))
    repeated = {k for k, c in edge_keys.items() if c >= repeat_threshold}

    # ---- Bước 4: TOC (mục lục nhúng) -> đánh dấu tiêu đề
    toc = []
    try:
        toc = [(lvl, title.strip(), page) for lvl, title, page in doc.get_toc(simple=True) if title.strip()]
    except Exception:  # noqa: BLE001
        toc = []
    toc_by_page: dict[int, list[tuple[int, str]]] = {}
    for lvl, title, page in toc:
        if lvl <= 3 and page >= 1:
            toc_by_page.setdefault(page - 1, []).append((lvl, title))

    # ---- Bước 5: ghép dòng -> đoạn, nối đoạn bị ngắt qua trang
    blocks: list[dict] = []

    def ends_sentence(t: str) -> bool:
        t = t.rstrip()
        return bool(t) and t[-1] in ".!?…:;\"”’»)]"

    def add_block(text: str, kind: str, level: int = 0, page: int = 0) -> None:
        text = text.strip()
        if not text:
            return
        if kind == "p" and blocks and blocks[-1]["kind"] == "p" and not blocks[-1].get("closed"):
            prev = blocks[-1]["text"]
            first = text.lstrip()[:1]
            if not ends_sentence(prev) and (first.islower() or first in ",;)") :
                if prev.endswith("-") and first.islower():
                    blocks[-1]["text"] = prev[:-1] + text
                else:
                    blocks[-1]["text"] = prev + " " + text
                return
        blocks.append({"text": text, "kind": kind, "level": level, "page": page})

    for pno, pblocks in enumerate(pages):
        if pno in ocr_blocks:
            for b in ocr_blocks[pno]:
                add_block(b["text"], "p", page=pno)
            continue
        pending_toc = list(toc_by_page.get(pno, []))
        for b in pblocks:
            raw = " ".join(l["text"].strip() for l in b["lines"])
            key = _norm_key(raw)
            if (b["y0"] < 0.09 or b["y1"] > 0.91) and (key in repeated or _PAGE_NUM.match(raw)):
                continue
            if _PAGE_NUM.match(raw):
                continue
            if n >= 12 and _TOC_DOT_LINE.match(raw):
                continue
            # tách block thành đoạn: dòng thụt đầu hoặc dòng trước kết câu và ngắn
            sizes = [l["size"] for l in b["lines"]]
            avg_size = statistics.mean(sizes) if sizes else body_size
            # chú thích cuối trang (cỡ chữ nhỏ ở vùng cuối trang sách nghiên cứu)
            if (
                b["y0"] >= 0.68
                and avg_size <= body_size * 0.88
                and (_FOOTNOTE_START.match(raw) or (b["y0"] >= 0.78 and avg_size <= body_size * 0.83 and re.match(r"^\s*\d{1,3}[.)\s]+\S", raw)))
            ):
                add_block(raw, "fn", page=pno)
                continue
            all_bold = all(l["bold"] for l in b["lines"])
            short = len(raw) < 160
            kind, level = "p", 0
            if short and (avg_size >= body_size * 1.18 or (all_bold and avg_size >= body_size * 0.98 and not ends_sentence(raw))):
                kind = "h"
                level = 1 if avg_size >= body_size * 1.5 else (2 if avg_size >= body_size * 1.18 else 3)
            # khớp với mục lục nhúng
            if pending_toc:
                rk = re.sub(r"\W+", "", raw.lower())
                for i, (lvl, title) in enumerate(pending_toc):
                    tk = re.sub(r"\W+", "", title.lower())
                    if tk and (rk.startswith(tk[:25]) or tk.startswith(rk[:25])) and len(raw) < 250:
                        kind, level = "h", lvl
                        pending_toc.pop(i)
                        break
            if kind == "h":
                add_block(raw, "h", level, pno)
                continue
            # chia đoạn trong block
            cur = ""
            min_x = min(l["x0"] for l in b["lines"])
            max_x1 = max(l["x1"] for l in b["lines"])
            width = max(1.0, max_x1 - min_x)
            line_lens = [len(l["text"].strip()) for l in b["lines"]]
            max_len = max(line_lens) if line_lens else 0
            for i, l in enumerate(b["lines"]):
                t = l["text"].strip()
                indent = l["x0"] - min_x > 8
                if cur and (indent and i > 0) and ends_sentence(cur):
                    add_block(cur, "p", page=pno)
                    cur = t
                    continue
                if cur.endswith("-") and t[:1].islower():
                    cur = cur[:-1] + t
                else:
                    cur = (cur + " " + t) if cur else t
                # dòng kết câu mà kết thúc sớm (còn trống bên phải) => hết đoạn
                short_line = len(t) < max_len * 0.6 or (max_x1 - l["x1"]) > width * 0.15
                if ends_sentence(t) and short_line and i < len(b["lines"]) - 1:
                    add_block(cur, "p", page=pno)
                    cur = ""
            if cur:
                add_block(cur, "p", page=pno)
        if pno % 50 == 0:
            progress(0.96 + 0.03 * pno / n, f"Đang ghép đoạn văn (trang {pno + 1}/{n})...")

    if not blocks:
        raise ExtractError("Không tìm thấy chữ nào trong file PDF.")
    return blocks


# ----------------------------------------------------------------------------- HTML / EPUB
_BLOCK_TAGS = {
    "p", "div", "section", "article", "blockquote", "li", "ul", "ol", "dl", "dt", "dd",
    "h1", "h2", "h3", "h4", "h5", "h6", "pre", "tr", "table", "figcaption", "header",
    "footer", "aside", "nav", "br", "hr", "title", "body", "main",
}
_SKIP_TAGS = {"script", "style", "head", "noscript", "svg", "math", "rt", "rp", "sup"}


def html_to_blocks(html: str | bytes) -> list[dict]:
    from bs4 import BeautifulSoup, NavigableString, Tag

    soup = BeautifulSoup(html, "html.parser")
    body = soup.body or soup
    blocks: list[dict] = []
    buf: list[str] = []
    state = {"heading": 0}

    def flush():
        text = "".join(buf).strip()
        buf.clear()
        if text:
            if state["heading"]:
                blocks.append({"text": text, "kind": "h", "level": state["heading"]})
            else:
                blocks.append({"text": text, "kind": "p"})

    def walk(node):
        for child in node.children:
            if isinstance(child, NavigableString):
                if child.__class__.__name__ in ("Comment", "Doctype", "ProcessingInstruction", "CData"):
                    continue
                buf.append(str(child))
            elif isinstance(child, Tag):
                name = (child.name or "").lower().split(":")[-1]
                if name in _SKIP_TAGS:
                    continue
                if name in _BLOCK_TAGS:
                    flush()
                    old = state["heading"]
                    if re.fullmatch(r"h[1-6]", name):
                        state["heading"] = int(name[1])
                    if name in ("td", "th"):
                        buf.append(" ")
                    walk(child)
                    flush()
                    state["heading"] = old
                else:
                    if name in ("td", "th"):
                        buf.append(", ")
                    walk(child)

    walk(body)
    flush()
    return blocks


def extract_epub(data: bytes, progress: Progress = _noop) -> list[dict]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ExtractError("File EPUB bị hỏng.") from e
    try:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
        opf_path = container.find(".//c:rootfile", ns).get("full-path")
        opf = ET.fromstring(z.read(opf_path))
    except Exception as e:  # noqa: BLE001
        raise ExtractError("Không đọc được cấu trúc EPUB (có thể bị khoá DRM).") from e
    base = os.path.dirname(opf_path)
    opf_ns = {"o": "http://www.idpf.org/2007/opf"}
    manifest = {it.get("id"): it.get("href") for it in opf.findall(".//o:manifest/o:item", opf_ns)}
    spine = [ir.get("idref") for ir in opf.findall(".//o:spine/o:itemref", opf_ns)]
    from urllib.parse import unquote

    blocks: list[dict] = []
    for i, idref in enumerate(spine):
        href = manifest.get(idref)
        if not href:
            continue
        path = os.path.normpath(os.path.join(base, unquote(href))).replace("\\", "/")
        try:
            html = z.read(path)
        except KeyError:
            continue
        blocks.extend(html_to_blocks(html))
        progress(i / max(1, len(spine)), f"Đang đọc chương {i + 1}/{len(spine)}...")
    if not blocks:
        raise ExtractError("Không tìm thấy nội dung trong EPUB.")
    return blocks


# ----------------------------------------------------------------------------- TXT
def decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1258", errors="replace")


def text_to_blocks(text: str, by_line: bool = False) -> list[dict]:
    text = normalize_text(text)
    blocks = []
    paras = re.split(r"\n\s*\n", text)
    if by_line or (len(paras) <= max(2, text.count("\n") // 8) and text.count("\n") > 1):
        paras = text.split("\n")  # mỗi dòng là một đoạn (RTF, .doc, TXT không có dòng trống)
    for p in paras:
        lines = [l.strip() for l in p.splitlines() if l.strip()]
        if not lines:
            continue
        buf: list[str] = []
        for ln in lines:
            if len(ln) <= 200 and _INLINE_HEADING_LINE.match(ln):
                if buf:
                    blocks.append({"text": " ".join(buf), "kind": "p", "level": 0})
                    buf.clear()
                blocks.append({"text": ln, "kind": "h", "level": 1})
            elif len(ln) <= 360 and _FOOTNOTE_START.match(ln):
                if buf:
                    blocks.append({"text": " ".join(buf), "kind": "p", "level": 0})
                    buf.clear()
                blocks.append({"text": ln, "kind": "fn", "level": 0})
            else:
                buf.append(ln)
        if buf:
            t = " ".join(buf)
            kind = "h" if (len(t) <= 180 and _INLINE_HEADING_LINE.match(t)) else "p"
            blocks.append({"text": t, "kind": kind, "level": 1})
    return blocks


# ----------------------------------------------------------------------------- Word cũ (.doc), RTF
def extract_doc(data: bytes, progress: Progress = _noop) -> list[dict]:
    """Word 97-2003: dùng antiword (hoặc catdoc) có sẵn trên máy chủ."""
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        progress(0.2, "Đang đọc file Word đời cũ (.doc)...")
        text = ""
        if shutil.which("antiword"):
            r = subprocess.run(["antiword", "-w", "0", "-m", "UTF-8.txt", path], capture_output=True, timeout=180)
            text = r.stdout.decode("utf-8", errors="ignore")
        if len(text.strip()) < 20 and shutil.which("catdoc"):
            r = subprocess.run(["catdoc", "-d", "utf-8", "-w", path], capture_output=True, timeout=180)
            text = r.stdout.decode("utf-8", errors="ignore")
        if not text.strip():
            if data[:4] == b"PK\x03\x04":  # thực ra là .docx bị đặt sai đuôi
                return extract_docx(data, progress)
            if data[:5] in (b"{\\rtf", b"{\\rtf1"[:5]):
                return extract_rtf(data, progress)
            raise ExtractError("Không đọc được file .doc này. Hãy mở bằng Word → Lưu thành (Save As) → .docx rồi tải lên lại.")
        return text_to_blocks(text, by_line=True)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def extract_rtf(data: bytes, progress: Progress = _noop) -> list[dict]:
    from striprtf.striprtf import rtf_to_text

    progress(0.3, "Đang đọc file RTF...")
    raw = data.decode("latin-1")  # RTF là ASCII, ký tự Việt nằm trong mã \uN hoặc \'xx
    m = re.search(r"\\ansicpg(\d+)", raw)
    enc = f"cp{m.group(1)}" if m else "cp1258"
    try:
        text = rtf_to_text(raw, encoding=enc, errors="ignore")
    except TypeError:
        text = rtf_to_text(raw)
    return text_to_blocks(text, by_line=True)


# ----------------------------------------------------------------------------- OpenDocument (.odt), PowerPoint (.pptx)
def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def extract_odt(data: bytes, progress: Progress = _noop) -> list[dict]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        root = ET.fromstring(z.read("content.xml"))
    except Exception as e:  # noqa: BLE001
        raise ExtractError("Không đọc được file OpenDocument.") from e
    progress(0.4, "Đang đọc file OpenDocument...")
    blocks: list[dict] = []

    def text_of(el) -> str:
        parts = [el.text or ""]
        for ch in el:
            name = _xml_local(ch.tag)
            if name == "s":
                parts.append(" ")
            elif name in ("tab", "line-break"):
                parts.append(" ")
            elif name not in ("note", "annotation"):
                parts.append(text_of(ch))
            parts.append(ch.tail or "")
        return "".join(parts)

    for el in root.iter():
        name = _xml_local(el.tag)
        if name == "h":
            lvl = el.get("{urn:oasis:names:tc:opendocument:xmlns:text:1.0}outline-level") or "1"
            blocks.append({"text": text_of(el), "kind": "h", "level": int(lvl) if lvl.isdigit() else 1})
        elif name == "p":
            t = text_of(el)
            if t.strip():
                blocks.append({"text": t, "kind": "p"})
    if not blocks:
        raise ExtractError("Không tìm thấy nội dung trong file.")
    return blocks


def extract_pptx(data: bytes, progress: Progress = _noop) -> list[dict]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ExtractError("File PowerPoint bị hỏng.") from e
    slides = sorted(
        (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)),
    )
    if not slides:
        raise ExtractError("Không tìm thấy trang chiếu nào.")
    a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    blocks: list[dict] = []
    for idx, name in enumerate(slides, 1):
        root = ET.fromstring(z.read(name))
        paras = []
        for p in root.iter(f"{a_ns}p"):
            t = "".join(r.text or "" for r in p.iter(f"{a_ns}t")).strip()
            if t:
                paras.append(t)
        if not paras:
            continue
        title = paras[0] if len(paras[0]) < 120 else ""
        blocks.append({"text": f"Trang chiếu {idx}. {title}".strip(), "kind": "h", "level": 1})
        for t in (paras[1:] if title else paras):
            blocks.append({"text": t if t.endswith((".", "!", "?", ":")) else t + ".", "kind": "p"})
        progress(idx / len(slides), f"Đang đọc trang chiếu {idx}/{len(slides)}...")
    return blocks


# ----------------------------------------------------------------------------- FB2, ảnh chụp
def extract_fb2(data: bytes, progress: Progress = _noop) -> list[dict]:
    if data[:2] == b"PK":  # .fb2.zip
        z = zipfile.ZipFile(io.BytesIO(data))
        data = z.read(next(n for n in z.namelist() if n.lower().endswith(".fb2")))
    progress(0.4, "Đang đọc sách FB2...")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ExtractError("File FB2 bị hỏng.") from e
    blocks: list[dict] = []

    def walk(el, depth: int) -> None:
        for ch in el:
            name = _xml_local(ch.tag)
            if name == "binary":
                continue
            if name == "title":
                t = " ".join("".join(p.itertext()).strip() for p in ch if "".join(p.itertext()).strip())
                if t:
                    blocks.append({"text": t, "kind": "h", "level": min(6, depth)})
            elif name in ("p", "v", "subtitle", "text-author"):
                t = "".join(ch.itertext()).strip()
                if t:
                    blocks.append({"text": t, "kind": "h" if name == "subtitle" else "p", "level": min(6, depth + 1)})
            elif name in ("section", "body", "poem", "stanza", "cite", "epigraph"):
                walk(ch, depth + (1 if name == "section" else 0))

    for body in root:
        if _xml_local(body.tag) == "body":
            walk(body, 1)
    if not blocks:
        raise ExtractError("Không tìm thấy nội dung trong sách FB2.")
    return blocks


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}


def _prepare_scan_png(data: bytes) -> bytes:
    """Chuẩn bị ảnh chụp trang sách: thu nhỏ hợp lý, chuyển xám và làm nét tương phản nền giấy - chữ."""
    import pymupdf

    try:
        pix = pymupdf.Pixmap(data)
    except Exception as e:  # noqa: BLE001
        raise ExtractError("Không mở được ảnh (hỗ trợ JPG, PNG, WEBP, BMP, TIFF).") from e
    if pix.alpha or pix.n > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    longest = max(pix.width, pix.height)
    if longest > 2400:
        f = 2400 / longest
        pix = pymupdf.Pixmap(pix, int(pix.width * f), int(pix.height * f), None)
    gray = pymupdf.Pixmap(pymupdf.csGRAY, pix)
    try:
        import numpy as np

        arr = np.frombuffer(gray.samples, dtype=np.uint8).astype(np.float32)
        lo, hi = np.percentile(arr, [3, 94])
        if hi - lo > 25:
            stretched = np.clip((arr - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
            gray = pymupdf.Pixmap(pymupdf.csGRAY, gray.width, gray.height, stretched.tobytes(), False)
    except Exception:  # noqa: BLE001
        pass
    return gray.tobytes("png")


def extract_image(data: bytes, progress: Progress = _noop) -> list[dict]:
    """Ảnh chụp trang sách / tài liệu -> nhận dạng chữ (OCR tiếng Việt)."""
    if not _tesseract_available():
        raise ExtractError("Máy chủ chưa có bộ nhận dạng chữ (OCR) để đọc ảnh.")
    progress(0.2, "Đang làm nét ảnh trang sách...")
    png = _prepare_scan_png(data)
    progress(0.4, "Đang nhận dạng chữ trong ảnh (có thể mất 1-3 phút)...")
    text = _ocr_page(png, "vie+eng", timeout=600)
    blocks = _ocr_text_to_blocks(normalize_text(text))
    if not blocks:
        raise ExtractError("Không nhận ra chữ nào trong ảnh. Hãy chụp rõ, thẳng và đủ sáng.")
    return blocks


def extract_images(images: list[bytes], progress: Progress = _noop) -> list[dict]:
    """Nhận dạng liên tiếp nhiều ảnh chụp trang sách và ghép thành 1 tài liệu có mục lục từng trang."""
    if not _tesseract_available():
        raise ExtractError("Máy chủ chưa có bộ nhận dạng chữ (OCR) để đọc ảnh.")
    if not images:
        raise ExtractError("Chưa có ảnh trang sách nào.")
    total = len(images)
    blocks: list[dict] = []
    workers = max(1, min(total, int(os.environ.get("OCR_WORKERS", "2"))))
    progress(0.05, f"Đang làm nét {total} trang sách chụp...")
    pngs = [_prepare_scan_png(img) for img in images]
    done = 0
    results: dict[int, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(lambda idx=i, b=pngs[i]: (idx, _ocr_page(b, "vie+eng", timeout=600))) for i in range(total)]
        for fut in futs:
            idx, txt = fut.result()
            results[idx] = _ocr_text_to_blocks(normalize_text(txt))
            done += 1
            progress(0.1 + 0.88 * done / total, f"Đã nhận dạng trang {done}/{total}...")
    for i in range(total):
        page_blocks = results.get(i) or []
        if not page_blocks:
            continue
        if total > 1:
            blocks.append({"text": f"Trang chụp {i + 1}", "kind": "h", "level": 1})
        blocks.extend(page_blocks)
    if not blocks:
        raise ExtractError("Không nhận ra chữ nào trong các trang đã chụp. Hãy chụp rõ và đủ sáng.")
    return blocks


def _clean_md_inline(s: str) -> str:
    s = re.sub(r"<sup[^>]*>.*?</sup>", " ", s, flags=re.I | re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>~])", r"\1", s)
    s = re.sub(r"[*_`]{1,3}([^*_`]+)[*_`]{1,3}", r"\1", s)
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"[_─━═\-]{3,}", " ", s)
    return re.sub(r"\s+", " ", s).strip(" ,;-")


def extract_xlsx(data: bytes, progress: Progress = _noop) -> list[dict]:
    """Đọc bảng tính Excel (.xlsx) thuần Python, ghép tiêu đề cột với giá trị để nghe tự nhiên."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ExtractError("File Excel (.xlsx) bị hỏng.") from e
    progress(0.2, "Đang đọc bảng tính Excel...")
    shared: list[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        sroot = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in sroot:
            if _xml_local(si.tag) == "si":
                shared.append("".join(t.text or "" for t in si.iter() if _xml_local(t.tag) == "t").strip())

    sheet_titles: list[str] = []
    if "xl/workbook.xml" in z.namelist():
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        for el in wb.iter():
            if _xml_local(el.tag) == "sheet" and el.get("name"):
                sheet_titles.append(el.get("name", "").strip())

    sheets = sorted(
        (n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)),
    )
    blocks: list[dict] = []

    def col_idx(ref: str) -> int:
        letters = "".join(ch for ch in ref if ch.isalpha()).upper()
        n = 0
        for ch in letters:
            n = n * 26 + (ord(ch) - 64)
        return max(0, n - 1)

    for s_idx, sname in enumerate(sheets):
        root = ET.fromstring(z.read(sname))
        rows: list[list[str]] = []
        for row_el in root.iter():
            if _xml_local(row_el.tag) != "row":
                continue
            vals: dict[int, str] = {}
            for c_el in row_el:
                if _xml_local(c_el.tag) != "c":
                    continue
                ci = col_idx(c_el.get("r") or "A1")
                ctype = c_el.get("t") or ""
                val = ""
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.iter() if _xml_local(t.tag) == "t")
                else:
                    for ch in c_el:
                        if _xml_local(ch.tag) == "v" and ch.text is not None:
                            raw_v = ch.text.strip()
                            if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                                val = shared[int(raw_v)]
                            else:
                                val = raw_v
                val = re.sub(r"\s+", " ", val).strip()
                if val:
                    vals[ci] = val
            if vals:
                max_c = min(40, max(vals) + 1)
                rows.append([vals.get(k, "") for k in range(max_c)])
        if not rows:
            continue
        stitle = sheet_titles[s_idx] if s_idx < len(sheet_titles) else f"Bảng {s_idx + 1}"
        if len(sheets) > 1 or stitle:
            blocks.append({"text": stitle, "kind": "h", "level": 1})
        header: list[str] = []
        for r in rows:
            non_empty = [x for x in r if x]
            if not non_empty:
                continue
            if not header and len(non_empty) >= 2 and all(len(x) < 60 and not x.replace(".", "").isdigit() for x in non_empty):
                header = r
                continue
            if header and len(non_empty) >= 2:
                pairs = [f"{header[idx]}: {val}" if (idx < len(header) and header[idx]) else val
                         for idx, val in enumerate(r) if val]
                line = "; ".join(pairs)
            else:
                line = ", ".join(non_empty)
            if not line.endswith((".", "!", "?")):
                line += "."
            blocks.append({"text": line, "kind": "p"})
        progress((s_idx + 1) / max(1, len(sheets)), f"Đang đọc bảng {s_idx + 1}/{len(sheets)}...")
    if not blocks:
        raise ExtractError("File Excel không có dữ liệu chữ nào để đọc.")
    return blocks


def extract_csv_bytes(data: bytes) -> list[dict]:
    import csv

    txt = decode_text(data)
    reader = csv.reader(io.StringIO(txt))
    blocks: list[dict] = []
    header: list[str] = []
    for row in reader:
        cells = [re.sub(r"\s+", " ", c).strip() for c in row]
        non_empty = [c for c in cells if c]
        if not non_empty:
            continue
        if not header and len(non_empty) >= 2:
            header = cells
            continue
        if header and len(non_empty) >= 2:
            line = "; ".join(f"{header[i]}: {v}" if (i < len(header) and header[i]) else v for i, v in enumerate(cells) if v)
        else:
            line = ", ".join(non_empty)
        blocks.append({"text": line if line.endswith(".") else line + ".", "kind": "p"})
    if not blocks:
        raise ExtractError("File CSV rỗng.")
    return blocks


def extract_zip(data: bytes, progress: Progress = _noop) -> list[dict]:
    """Giải nén gói .zip chứa nhiều tài liệu (Word, PDF, Excel, TXT...) và ghép liền mạch."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ExtractError("File .zip bị hỏng.") from e
    entries = [
        info for info in z.infolist()
        if not info.is_dir()
        and not info.filename.startswith("__MACOSX/")
        and os.path.splitext(info.filename.lower())[1] in (SUPPORTED - {".zip"})
    ]
    if not entries:
        raise ExtractError("Trong gói .zip không có file tài liệu nào được hỗ trợ (PDF, Word, Excel, EPUB, TXT...).")
    entries = entries[:30]
    blocks: list[dict] = []
    unpacked = 0
    for idx, info in enumerate(entries):
        if info.file_size > 80 * 1024 * 1024 or unpacked + info.file_size > 150 * 1024 * 1024:
            continue
        unpacked += info.file_size
        base = os.path.basename(info.filename)
        clean_title = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", base).replace("_", " ").strip()
        progress(idx / len(entries), f"Đang đọc file {idx + 1}/{len(entries)} trong gói ZIP: {base}...")
        try:
            sub_blocks = extract(base, z.read(info.filename))
        except Exception:  # noqa: BLE001
            continue
        if sub_blocks:
            if len(entries) > 1 and clean_title:
                blocks.append({"text": clean_title, "kind": "h", "level": 1})
            blocks.extend(sub_blocks)
    if not blocks:
        raise ExtractError("Không trích xuất được nội dung từ các file trong gói .zip.")
    return blocks
# ----------------------------------------------------------------------------- bài báo từ đường link
def _check_public_url(url: str) -> None:
    import ipaddress
    import socket
    from urllib.parse import urlparse

    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ExtractError("Đường link không hợp lệ (cần bắt đầu bằng http:// hoặc https://).")
    try:
        infos = socket.getaddrinfo(u.hostname, None)
    except socket.gaierror as e:
        raise ExtractError("Không tìm thấy trang web này. Kiểm tra lại đường link.") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ExtractError("Không thể mở đường link nội bộ.")


def extract_url(url: str, progress: Progress = _noop) -> tuple[str, list[dict]]:
    """Tải trang web, lấy phần nội dung chính (bỏ menu, quảng cáo). Trả về (tiêu đề, blocks)."""
    import urllib.error
    import urllib.request

    url = url.strip()
    _check_public_url(url)
    progress(0.2, "Đang tải trang web...")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf,*/*;q=0.8",
        "Accept-Language": "vi,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            ctype = r.headers.get("Content-Type", "")
            cenc = (r.headers.get("Content-Encoding") or "").lower()
            raw = r.read(30 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429, 503):
            raise ExtractError(
                "Trang web này không cho đọc tự động (bị chặn). Hãy mở trang, bôi đen → sao chép nội dung "
                "rồi dán vào ô \"Dán nội dung chữ\", hoặc dùng link từ nguồn khác (chinhphu.vn, vbpl.vn...)."
            ) from e
        raise ExtractError(f"Không tải được trang web (lỗi {e.code}).") from e
    except Exception as e:  # noqa: BLE001
        raise ExtractError(f"Không tải được trang web ({e}).") from e
    try:
        if cenc == "gzip" or raw[:2] == b"\x1f\x8b":
            import gzip
            raw = gzip.decompress(raw)
        elif cenc == "deflate":
            import zlib
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
        elif cenc == "br":
            import brotli  # type: ignore
            raw = brotli.decompress(raw)
    except Exception as e:  # noqa: BLE001
        raise ExtractError("Không giải nén được nội dung trang web.") from e
    low_url = url.lower().split("?", 1)[0]
    if "pdf" in ctype or raw[:5] == b"%PDF-":
        return "", extract_pdf(raw, progress)
    if low_url.endswith((".docx", ".doc", ".rtf", ".odt", ".xlsx", ".epub")):
        return os.path.basename(low_url), extract(low_url, raw, progress)
    progress(0.6, "Đang lấy nội dung chính của bài...")
    m = re.search(rb'charset=["\']?([\w-]+)', raw[:4000])
    try:
        html = raw.decode(m.group(1).decode() if m else "utf-8", errors="replace")
    except LookupError:
        html = raw.decode("utf-8", errors="replace")
    title, blocks = "", []
    try:
        import trafilatura

        md = trafilatura.extract(html, url=url, output_format="markdown", include_comments=False,
                                 include_tables=True, favor_recall=True)
        meta = trafilatura.extract_metadata(html)
        title = (meta.title if meta and meta.title else "") or ""
        for para in re.split(r"\n\s*\n", md or ""):
            para = para.strip()
            if not para:
                continue
            if para.startswith("|"):  # bảng markdown -> mỗi hàng một đoạn, các ô cách nhau dấu phẩy
                for row in para.splitlines():
                    cells = [_clean_md_inline(c) for c in row.strip().strip("|").split("|")]
                    cells = [c for c in cells if c and not re.fullmatch(r":?-{2,}:?", c)]
                    if cells:
                        blocks.append({"text": ", ".join(cells), "kind": "p"})
                continue
            h = re.match(r"^(#{1,6})\s+(.*)", para)
            if h:
                ht = _clean_md_inline(h.group(2))
                if ht:
                    blocks.append({"text": ht, "kind": "h", "level": len(h.group(1))})
            else:
                para = re.sub(r"^[-*]\s+", "", para, flags=re.M)
                buf_lines: list[str] = []
                for ln in (_clean_md_inline(l) for l in para.splitlines()):
                    if not ln:
                        continue
                    if len(ln) <= 200 and _INLINE_HEADING_LINE.match(ln):
                        if buf_lines:
                            blocks.append({"text": " ".join(buf_lines), "kind": "p"})
                            buf_lines.clear()
                        blocks.append({"text": ln, "kind": "h", "level": 1})
                    else:
                        buf_lines.append(ln)
                if buf_lines:
                    blocks.append({"text": " ".join(buf_lines), "kind": "p"})
    except ImportError:
        pass
    if not blocks:
        blocks = html_to_blocks(html)
    # Nếu trang văn bản luật chỉ có lời dẫn ngắn (< 1600 ký tự) nhưng nhúng kèm link PDF/Word toàn văn -> tự tải file đính kèm
    if sum(len(b.get("text", "")) for b in blocks) < 1600:
        from urllib.parse import urljoin

        att = re.search(r'(?:href|src|file)=["\']?([^"\'\s&>]+?\.(?:pdf|docx|doc)(?:\?[^"\'\s&>]*)?)', html, re.I)
        if att:
            att_url = urljoin(url, att.group(1).strip())
            try:
                _check_public_url(att_url)
                progress(0.75, "Đang tải file văn bản toàn văn đính kèm...")
                areq = urllib.request.Request(att_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(areq, timeout=30) as ar:
                    araw = ar.read(30 * 1024 * 1024)
                att_blocks = extract(att_url.split("?", 1)[0], araw, progress)
                if att_blocks:
                    blocks.extend(att_blocks)
            except Exception:  # noqa: BLE001
                pass
    if not title:
        t = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        title = re.sub(r"\s+", " ", t.group(1)).strip() if t else url
    if title and not (blocks and blocks[0]["text"].strip() == title.strip()):
        blocks.insert(0, {"text": title, "kind": "h", "level": 1})
    return title[:200], blocks


# ----------------------------------------------------------------------------- dispatcher
SUPPORTED = {
    ".pdf", ".docx", ".doc", ".rtf", ".odt", ".pptx", ".xlsx", ".csv",
    ".epub", ".fb2", ".txt", ".md", ".html", ".htm", ".zip",
} | IMAGE_EXT


def extract(filename: str, data: bytes, progress: Progress = _noop) -> list[dict]:
    name = filename.lower()
    ext = os.path.splitext(name)[1]
    if ext == ".pdf" or data[:5] == b"%PDF-":
        return extract_pdf(data, progress)
    if ext == ".zip":
        return extract_zip(data, progress)
    if ext in (".xlsx", ".xlsm"):
        return extract_xlsx(data, progress)
    if ext == ".csv":
        return extract_csv_bytes(data)
    if ext == ".docx" or ext == ".docm" or ext == ".dotx":
        return extract_docx(data, progress)
    if ext in (".doc", ".dot"):
        return extract_doc(data, progress)
    if ext == ".rtf" or data[:5] == b"{\\rtf":
        return extract_rtf(data, progress)
    if ext in (".odt", ".ott"):
        return extract_odt(data, progress)
    if ext in (".pptx", ".ppsx"):
        return extract_pptx(data, progress)
    if ext == ".epub":
        return extract_epub(data, progress)
    if ext == ".fb2" or name.endswith(".fb2.zip"):
        return extract_fb2(data, progress)
    if ext in IMAGE_EXT:
        return extract_image(data, progress)
    if ext in (".html", ".htm", ".xhtml"):
        return html_to_blocks(decode_text(data))
    if ext in (".txt", ".md", ".text"):
        return text_to_blocks(decode_text(data))
    if ext == ".xls":
        raise ExtractError("File Excel đời cũ (.xls) chưa hỗ trợ trực tiếp. Hãy mở bằng Excel → Lưu thành .xlsx hoặc .pdf.")
    if ext == ".ppt":
        raise ExtractError("File PowerPoint đời cũ (.ppt) chưa hỗ trợ. Hãy mở bằng PowerPoint → Lưu thành .pptx.")
    if ext in (".mobi", ".azw", ".azw3"):
        raise ExtractError("Sách Kindle (.mobi/.azw3) chưa hỗ trợ. Hãy đổi sang EPUB (ví dụ bằng Calibre) rồi tải lên.")
    raise ExtractError(f"Định dạng {ext or 'không rõ'} chưa được hỗ trợ.")
