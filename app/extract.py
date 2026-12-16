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


def _norm_key(s: str) -> str:
    return re.sub(r"\d+", "#", s.strip().lower())


def _tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def _ocr_page(png: bytes, lang: str) -> str:
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(png)
        path = f.name
    try:
        out = subprocess.run(
            ["tesseract", path, "stdout", "-l", lang, "--psm", "3"],
            capture_output=True, timeout=180,
        )
        return out.stdout.decode("utf-8", errors="ignore")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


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
            workers = max(1, int(os.environ.get("OCR_WORKERS", "2")))
            # render tuần tự (pymupdf không an toàn đa luồng), OCR song song theo lô để tiết kiệm RAM
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for start in range(0, len(scanned_pages), workers * 2):
                    futures = []
                    for pno in scanned_pages[start:start + workers * 2]:
                        pix = doc[pno].get_pixmap(dpi=220, colorspace=pymupdf.csGRAY)
                        futures.append(ex.submit(lambda p=pno, b=pix.tobytes("png"): (p, _ocr_page(b, "vie+eng"))))
                        del pix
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
            # tách block thành đoạn: dòng thụt đầu hoặc dòng trước kết câu và ngắn
            sizes = [l["size"] for l in b["lines"]]
            avg_size = statistics.mean(sizes) if sizes else body_size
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


def text_to_blocks(text: str) -> list[dict]:
    text = normalize_text(text)
    blocks = []
    paras = re.split(r"\n\s*\n", text)
    if len(paras) <= 2 and text.count("\n") > 5:
        paras = text.split("\n")
    for p in paras:
        lines = [l.strip() for l in p.splitlines() if l.strip()]
        if not lines:
            continue
        t = " ".join(lines)
        kind = "h" if (len(t) < 90 and re.match(r"^(chương|phần|mục|bài|chapter|part)\b", t, re.I)) else "p"
        blocks.append({"text": t, "kind": kind, "level": 1})
    return blocks


# ----------------------------------------------------------------------------- dispatcher
SUPPORTED = {".pdf", ".docx", ".epub", ".txt", ".md", ".html", ".htm"}


def extract(filename: str, data: bytes, progress: Progress = _noop) -> list[dict]:
    ext = os.path.splitext(filename.lower())[1]
    if ext == ".pdf" or data[:5] == b"%PDF-":
        return extract_pdf(data, progress)
    if ext == ".docx":
        return extract_docx(data, progress)
    if ext == ".epub":
        return extract_epub(data, progress)
    if ext in (".html", ".htm"):
        return html_to_blocks(decode_text(data))
    if ext in (".txt", ".md"):
        return text_to_blocks(decode_text(data))
    if ext == ".doc":
        raise ExtractError("File .doc (Word đời cũ) chưa hỗ trợ. Hãy mở bằng Word → Lưu thành (Save As) → chọn .docx rồi tải lên lại.")
    raise ExtractError(f"Định dạng {ext or 'không rõ'} chưa được hỗ trợ. Hỗ trợ: PDF, Word (.docx), EPUB, TXT.")
