"""Làm sạch văn bản, tách câu và chia đoạn đọc (segment) cho TTS tiếng Việt."""
from __future__ import annotations

import re
import unicodedata

# Ký tự điều khiển / vô hình hay gặp trong PDF, Word
_INVISIBLE = re.compile(r"[\u00ad\u200b\u200c\u200d\u2060\ufeff\u0000-\u0008\u000b\u000c\u000e-\u001f]")
_LEADERS = re.compile(r"(?:\s*[.·…_\-–]\s*){4,}")  # "Chương 1 ........ 5"
_SPACES = re.compile(r"[ \t\u00a0\u2000-\u200a\u202f\u3000]+")
_BULLETS = re.compile(r"^[\u2022\u25cf\u25aa\u25a0\u25e6\u2023\u2043\u2219\uf0b7\uf0a7\uf0d8\uf076\u27a2\u2713\u2714\u2605\u2606\u2756\u25c6\u25c7\u25a1\u25ba\u25b6\u27a4\u2726\-–—*•]+\s*")

# Viết tắt thường gặp — không coi dấu chấm sau chúng là hết câu
_ABBR = {
    "tp", "tt", "ts", "ths", "pgs", "gs", "bs", "ks", "cn", "q", "p", "st", "sđd", "tr",
    "mr", "mrs", "ms", "dr", "prof", "vs", "etc", "no", "vol", "fig", "ed", "inc", "ltd", "co",
    "đ", "ng", "nxb", "tw", "ub", "ubnd", "hđnd", "v.v", "vv", "tk", "ct", "kt", "pct",
}

_TERMINAL = ".!?…"
_CLOSERS = "\"'”’»)]}"


def normalize_text(s: str) -> str:
    """Chuẩn hoá Unicode (NFC) để tiếng Việt dựng sẵn/tổ hợp đọc đúng, bỏ ký tự rác."""
    if not s:
        return ""
    s = unicodedata.normalize("NFC", s)
    s = _INVISIBLE.sub("", s)
    s = s.replace("\r", "\n").replace("\t", " ")
    s = s.replace("\ufb01", "fi").replace("\ufb02", "fl")
    return s


def clean_paragraph(s: str) -> str:
    s = normalize_text(s)
    s = s.replace("\n", " ")
    s = _LEADERS.sub(" ", s)
    s = _BULLETS.sub("", s.strip())
    s = _SPACES.sub(" ", s).strip()
    # bỏ khoảng trắng trước dấu câu
    s = re.sub(r"\s+([,.;:!?…%)\]}”’])", r"\1", s)
    s = re.sub(r"([(\[{“‘])\s+", r"\1", s)
    return s


def is_noise(s: str) -> bool:
    """Đoạn không có chữ đáng đọc (chỉ số trang, ký hiệu...)."""
    if not s:
        return True
    letters = sum(ch.isalpha() for ch in s)
    if letters == 0:
        return True
    return False


def split_sentences(text: str) -> list[str]:
    """Tách câu, tránh cắt ở các chữ viết tắt (TP. HCM, PGS. TS, v.v.) và số thập phân."""
    sentences: list[str] = []
    start = 0
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in _TERMINAL:
            j = i + 1
            while j < n and (text[j] in _TERMINAL or text[j] in _CLOSERS):
                j += 1
            if j >= n:
                break
            if not text[j].isspace():
                i = j
                continue
            # từ ngay trước dấu chấm
            if ch == ".":
                k = i - 1
                while k >= start and not text[k].isspace():
                    k -= 1
                word = text[k + 1:i].strip("(\"'“‘").lower()
                if word in _ABBR or (len(word) == 1 and word.isalpha()):
                    i = j
                    continue
                if re.fullmatch(r"[ivxlc]+", word) and len(word) <= 4 and text[k + 1:i].isupper():
                    # số La Mã đầu mục "I. Mở đầu" -> giữ làm ranh giới hợp lệ
                    pass
            # ký tự kế tiếp phải là đầu câu mới (hoa, số, mở ngoặc/ngoặc kép)
            m = j
            while m < n and text[m].isspace():
                m += 1
            if m < n and (text[m].isupper() or text[m].isdigit() or text[m] in "\"'“‘([-–—"):
                sentences.append(text[start:j].strip())
                start = m
                i = m
                continue
            i = j
            continue
        i += 1
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return [s for s in sentences if s]


def _split_long(sentence: str, limit: int) -> list[str]:
    """Câu quá dài -> cắt tại dấu phẩy/chấm phẩy, cuối cùng mới cắt theo khoảng trắng."""
    if len(sentence) <= limit:
        return [sentence]
    parts: list[str] = []
    for sep in ("; ", ": ", ", ", " – ", " - ", " "):
        pieces = sentence.split(sep)
        if len(pieces) < 2:
            continue
        cur = ""
        for idx, piece in enumerate(pieces):
            add = piece + (sep.rstrip() if idx < len(pieces) - 1 else "")
            if cur and len(cur) + 1 + len(add) > limit:
                parts.append(cur.strip())
                cur = add
            else:
                cur = (cur + " " + add) if cur else add
        if cur.strip():
            parts.append(cur.strip())
        if all(len(p) <= limit * 1.3 for p in parts):
            return parts
        parts = []
    # bất đắc dĩ: cắt cứng
    return [sentence[i:i + limit] for i in range(0, len(sentence), limit)]


def make_segments(paragraph: str, target: int = 300, hard_limit: int = 600) -> list[str]:
    """Gom câu thành các đoạn đọc ~target ký tự (đủ ngắn để phát nhanh, đủ dài để ngữ điệu tự nhiên)."""
    sentences: list[str] = []
    for s in split_sentences(paragraph):
        sentences.extend(_split_long(s, hard_limit))
    segs: list[str] = []
    cur = ""
    for s in sentences:
        if not cur:
            cur = s
        elif len(cur) + 1 + len(s) <= target:
            cur += " " + s
        else:
            segs.append(cur)
            cur = s
    if cur:
        segs.append(cur)
    return segs


_MAJOR_HEADING = re.compile(
    r"^(câu|chương|phần|bài|chuyên đề|chủ đề|chapter|part|lesson)\s+([0-9]{1,3}|[ivxlc]{1,6})\s*[:.\-–—)]",
    re.I,
)


def build_document(blocks: list[dict], title: str) -> dict:
    """blocks: [{"text": str, "kind": "h"|"p", "level": int}] -> cấu trúc tài liệu gửi về trình duyệt.

    Trả về {title, paragraphs:[{k, s:[seg...]}], chapters:[{title, p}], chars}
    """
    paragraphs: list[dict] = []
    chapters: list[dict] = []
    total = 0
    prev_text = None
    major_seen = False
    for b in blocks:
        text = clean_paragraph(b.get("text", ""))
        if is_noise(text):
            continue
        if text == prev_text and len(text) < 80:
            continue  # trùng lặp liền kề (tiêu đề chạy lặp)
        prev_text = text
        kind = b.get("kind", "p")
        if kind == "h" and len(text) > 300:
            kind = "p"
        # "CÂU 1: ...", "CHƯƠNG II. ...", "Phần 3 - ..." -> tiêu đề cấp cao nhất
        if len(text) <= 300 and _MAJOR_HEADING.match(text):
            kind = "h"
            b = dict(b, level=1)
            major_seen = True
        elif kind == "h" and int(b.get("level", 1) or 1) <= 1 and major_seen:
            b = dict(b, level=2)  # các tiêu đề khác nằm dưới "Câu/Chương"
        segs = make_segments(text)
        if not segs:
            continue
        if kind == "h":
            level = int(b.get("level", 1) or 1)
            chapters.append({"title": text[:120], "p": len(paragraphs), "l": level})
            paragraphs.append({"k": "h", "l": level, "s": segs})
        else:
            paragraphs.append({"k": "p", "s": segs})
        total += len(text)
    return {"title": title, "paragraphs": paragraphs, "chapters": chapters, "chars": total}
