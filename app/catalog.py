"""Chuẩn hóa bảng mã tiếng Việt cũ (TCVN3 / VNI) và biên mục Kho sách khoa học."""
from __future__ import annotations

import re
import unicodedata

# =====================================================================
# 1. BẢNG MÃ TCVN3 (ABC / .VnTime / .VnTimeH) -> UNICODE DỰNG SẴN (NFC)
# =====================================================================
_TCVN3_RAW: dict[str, str] = {
    "\xa1": "Ă", "\xa2": "Â", "\xa3": "Ê", "\xa4": "Ô", "\xa5": "Ơ", "\xa6": "Ư", "\xa7": "Đ",
    "\xa8": "ă", "\xa9": "â", "\xaa": "ê", "\xab": "ô", "\xac": "ơ", "\xad": "ư", "\u2212": "ư", "\xae": "đ",
    "\xb5": "à", "\xb6": "ả", "\xb7": "ã", "\xb8": "á", "\xb9": "ạ",
    "\xbb": "ằ", "\xbc": "ẳ", "\xbd": "ẵ", "\xbe": "ắ", "\xc6": "ặ",
    "\xc7": "ầ", "\xc8": "ẩ", "\xc9": "ẫ", "\xca": "ấ", "\xcb": "ậ",
    "\xcc": "è", "\xce": "ẻ", "\xcf": "ẽ", "\xd0": "é", "\xd1": "ẹ",
    "\xd2": "ề", "\xd3": "ể", "\xd4": "ễ", "\xd5": "ế", "\xd6": "ệ",
    "\xd7": "ì", "\xd8": "ỉ", "\xdc": "ĩ", "\xdd": "í", "\xde": "ị",
    "\xdf": "ò", "\xe1": "ỏ", "\xe2": "õ", "\xe3": "ó", "\xe4": "ọ",
    "\xe5": "ồ", "\xe6": "ổ", "\xe7": "ỗ", "\xe8": "ố", "\xe9": "ộ",
    "\xea": "ờ", "\xeb": "ở", "\xec": "ỡ", "\xed": "ớ", "\xee": "ợ",
    "\xef": "ù", "\xf1": "ủ", "\xf2": "ũ", "\xf3": "ú", "\xf4": "ụ",
    "\xf5": "ừ", "\xf6": "ử", "\xf7": "ữ", "\xf8": "ứ", "\xf9": "ự",
    "\xfa": "ỳ", "\xfb": "ỷ", "\xfc": "ỹ", "\xfd": "ý", "\xfe": "ỵ",
}
_TCVN3_TRANS = str.maketrans(_TCVN3_RAW)

# Các ký tự ĐỘC QUYỀN của TCVN3 (không bao giờ xuất hiện trong VNI-Windows hay Unicode chuẩn)
_TCVN3_EXCLUSIVE_HIT = re.compile(
    r"(?:[A-Za-z][\xa8-\xac\xae\xb5-\xb9\xbb-\xbe\xc6-\xcb\xd0\xd2-\xd8\xdc-\xdf\u2212]"
    r"|[\xa1-\xa7\xae][A-Za-z\xa8-\xac\xb5-\xfe\u2212])"
)
# Các ký tự tiếng Việt Unicode mở rộng (U+0102..U+1EF9)
_UNICODE_VI_EXT = re.compile(r"[\u0102\u0103\u0110\u0111\u0128\u0129\u0168\u0169\u01a0\u01a1\u01af\u01b0\u1ea0-\u1ef9]")
_WORD_RE = re.compile(r"[A-Za-zÀ-ỹ]+")


def is_tcvn3_text(text: str) -> bool:
    if not text:
        return False
    sample = text[:25000]
    hits = len(_TCVN3_EXCLUSIVE_HIT.findall(sample))
    if hits < 2:
        return False
    uni_ext = len(_UNICODE_VI_EXT.findall(sample))
    return hits > uni_ext * 3


def _restore_vntimeh_caps(line: str) -> str:
    """Khôi phục chữ IN HOA cho dòng dùng font tiêu đề .VnTimeH (nơi nguyên âm có dấu bị mã hóa ở vùng chữ thường)."""
    words = _WORD_RE.findall(line)
    if not words:
        return line

    def is_mixed_caps(w: str) -> bool:
        return len(w) >= 2 and any(c.isupper() for c in w[1:])

    def is_mostly_upper(w: str) -> bool:
        return w.isupper() or (w[0].isupper() and is_mixed_caps(w))

    long_words = [w for w in words if len(w) >= 2]
    caps_line = (
        len(long_words) >= 2
        and sum(1 for w in long_words if is_mostly_upper(w)) >= max(2, int(len(long_words) * 0.6))
    )

    def fix_word(m: re.Match) -> str:
        w = m.group(0)
        if caps_line:
            return w.upper()
        if len(w) >= 2 and w[0].isupper() and any(c.isupper() for c in w[1:]):
            return w.upper()
        if len(w) >= 3 and w[0].islower() and any(c.isupper() for c in w[1:]):
            # "củA" -> "của"; nếu hầu hết là chữ HOA ("cỦa" -> "CỦA")
            return w.upper() if sum(1 for c in w if c.isupper()) >= 2 else w.lower()
        return w

    return _WORD_RE.sub(fix_word, line)


def tcvn3_to_unicode(text: str) -> str:
    if not text:
        return ""
    mapped = text.translate(_TCVN3_TRANS)
    lines = [_restore_vntimeh_caps(ln) for ln in mapped.split("\n")]
    return unicodedata.normalize("NFC", "\n".join(lines))


# =====================================================================
# 2. BẢNG MÃ VNI-WINDOWS -> UNICODE DỰNG SẴN (NFC)
# =====================================================================
_VNI_MAP: dict[str, str] = {
    "aê": "ă", "aù": "á", "aø": "à", "aû": "ả", "aõ": "ã", "aï": "ạ",
    "aâ": "â", "aá": "ấ", "aà": "ầ", "aå": "ẩ", "aã": "ẫ", "aä": "ậ",
    "aé": "ắ", "aè": "ằ", "aú": "ẳ", "aü": "ẵ", "aë": "ặ",
    "eâ": "ê", "eá": "ế", "eà": "ề", "eå": "ể", "eã": "ễ", "eä": "ệ",
    "eù": "é", "eø": "è", "eû": "ẻ", "eõ": "ẽ", "eï": "ẹ",
    "où": "ó", "oø": "ò", "oû": "ỏ", "oõ": "õ", "oï": "ọ",
    "oâ": "ô", "oá": "ố", "oà": "ồ", "oå": "ổ", "oã": "ỗ", "oä": "ộ",
    "ôù": "ớ", "ôø": "ờ", "ôû": "ở", "ôõ": "ỡ", "ôï": "ợ",
    "uù": "ú", "uø": "ù", "uû": "ủ", "uõ": "ũ", "uï": "ụ",
    "öù": "ứ", "öø": "ừ", "öû": "ử", "öõ": "ữ", "öï": "ự",
    "yù": "ý", "yø": "ỳ", "yû": "ỷ", "yõ": "ỹ", "yï": "ỵ",
    "iù": "í", "iø": "ì", "iû": "ỉ", "iõ": "ĩ", "iï": "ị",
    "AÊ": "Ă", "AÙ": "Á", "AØ": "À", "AÛ": "Ả", "AÕ": "Ã", "AÏ": "Ạ",
    "AÂ": "Â", "AÁ": "Ấ", "AÀ": "Ầ", "AÅ": "Ẩ", "AÃ": "Ẫ", "AÄ": "Ậ",
    "AÉ": "Ắ", "AÈ": "Ằ", "AÚ": "Ẳ", "AÜ": "Ẵ", "AË": "Ặ",
    "EÂ": "Ê", "EÁ": "Ế", "EÀ": "Ề", "EÅ": "Ể", "EÃ": "Ễ", "EÄ": "Ệ",
    "EÙ": "É", "EØ": "È", "EÛ": "Ẻ", "EÕ": "Ẽ", "EÏ": "Ẹ",
    "OÙ": "Ó", "OØ": "Ò", "OÛ": "Ỏ", "OÕ": "Õ", "OÏ": "Ọ",
    "OÂ": "Ô", "OÁ": "Ố", "OÀ": "Ồ", "OÅ": "Ổ", "OÃ": "Ỗ", "OÄ": "Ộ",
    "ÔÙ": "Ớ", "ÔØ": "Ờ", "ÔÛ": "Ở", "ÔÕ": "Ỡ", "ÔÏ": "Ợ",
    "UÙ": "Ú", "UØ": "Ù", "UÛ": "Ủ", "UÕ": "Ũ", "UÏ": "Ụ",
    "ÖÙ": "Ứ", "ÖØ": "Ừ", "ÖÛ": "Ử", "ÖÕ": "Ữ", "ÖÏ": "Ự",
    "YÙ": "Ý", "YØ": "Ỳ", "YÛ": "Ỷ", "YÕ": "Ỹ", "YÏ": "Ỵ",
    "æ": "ỉ", "ó": "ĩ", "ò": "ị", "Æ": "Ỉ", "Ó": "Ĩ", "Ò": "Ị",
    "ö": "ư", "Ö": "Ư", "ô": "ơ", "Ô": "Ơ", "ñ": "đ", "Ñ": "Đ",
}
_VNI_TOKEN_RE = re.compile("|".join(re.escape(k) for k in sorted(_VNI_MAP, key=len, reverse=True)))
_VNI_DETECT = re.compile(r"(?:[aeiouyAEIOUY][ùøûõïÙØÛÕÏ]|[aeoAEO][âáàåãäÂÁÀÅÃÄ]|a[êéèúüë]|A[ÊÉÈÚÜË]|[ôöÔÖ][ùøûõïÙØÛÕÏ])")


def is_vni_text(text: str) -> bool:
    if not text:
        return False
    sample = text[:25000]
    hits = len(_VNI_DETECT.findall(sample))
    if hits < 4:
        return False
    uni_ext = len(_UNICODE_VI_EXT.findall(sample))
    return hits > uni_ext * 3


def vni_to_unicode(text: str) -> str:
    out = _VNI_TOKEN_RE.sub(lambda m: _VNI_MAP[m.group(0)], text)
    return unicodedata.normalize("NFC", out)


def fix_legacy_encoding(text: str, force_mode: str = "") -> tuple[str, str]:
    """Tự phát hiện và chuyển TCVN3 / VNI sang Unicode chuẩn. Trả về (text_moi, 'tcvn3'|'vni'|'')."""
    if not text:
        return text, ""
    if force_mode == "tcvn3" or (not force_mode and is_tcvn3_text(text)):
        return tcvn3_to_unicode(text), "tcvn3"
    if force_mode == "vni" or (not force_mode and is_vni_text(text)):
        return vni_to_unicode(text), "vni"
    return text, ""


# =====================================================================
# 3. LÀM SẠCH TIÊU ĐỀ TRANG CHẠY LẶP & SỬA NỘI DUNG TÀI LIỆU ĐÃ LƯU
# =====================================================================
_HCM_RUN_SOLO = re.compile(
    r"^(?:HỒ CHÍ MINH TOÀN TẬP(?:\s+(?:LẦN THỨ BA|\d{1,4}|[IVXLCDMivxlcdm]{1,8}))?"
    r"|LỜI GIỚI THIỆU(?:\s+(?:BỘ HỒ CHÍ MINH TOÀN TẬP|TẬP\s+\d{1,2}))?(?:\s+[IVXLCDMivxlcdm]{1,8})?"
    r"|[IVXLCDMivxlcdm]{1,7})$",
    re.I,
)
_HCM_RUN_INLINE = re.compile(
    r"^(?:HỒ CHÍ MINH TOÀN TẬP\s+(?:\d{1,4}|[IVXLCDMivxlcdm]{1,8})"
    r"|LỜI GIỚI THIỆU(?:\s+(?:BỘ HỒ CHÍ MINH TOÀN TẬP|TẬP\s+\d{1,2}))\s+[IVXLCDMivxlcdm]{1,8}"
    r"|[IVXLCDM]{1,6})\s+(?=[a-zà-ỹ“\"(])"
)


_BT_FOOTNOTE = re.compile(r"^\d{1,2}[.)]\s+.{3,340}\(BT\)\.?$")
_MD_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_SUP_TAG_RE = re.compile(r"</?sup>", re.I)


def _strip_inline_md(s: str) -> str:
    if "**" in s or "<sup" in s.lower():
        s = _SUP_TAG_RE.sub("", s)
        s = _MD_BOLD_RE.sub(r"\1", s)
        s = re.sub(r"(?:\\?_){3,}", "", s).strip()
    return s


def repair_stored_content(content: dict) -> tuple[dict, bool]:
    """Sửa bảng mã TCVN3/VNI, dọn tiêu đề chạy lặp đầu trang PDF và chuẩn hóa mục lục trên tài liệu đã lưu."""
    paras = content.get("paragraphs") or []
    if not paras:
        return content, False

    sample = "\n".join(" ".join(p.get("s") or []) for p in paras[:80])
    _, mode = fix_legacy_encoding(sample)

    changed = False
    new_paras: list[dict] = []
    cur_heading_prefix = ""
    for idx, p in enumerate(paras):
        segs = p.get("s") or []
        if mode:
            new_segs = [fix_legacy_encoding(s, force_mode=mode)[0].strip() for s in segs]
            if new_segs != segs:
                segs = new_segs
                changed = True
        md_segs = [_strip_inline_md(s) for s in segs]
        if md_segs != segs:
            segs = [x for x in md_segs if x]
            changed = True
        full = " ".join(segs).strip()
        if not full:
            changed = True
            continue
        pk = p.get("k") or "p"

        if pk == "h":
            cur_heading_prefix = fold_vi(full)[:22]

        # Sau trang bìa (đoạn 32 trở đi), đánh dấu tiêu đề trang chạy lặp & chú thích (BT) là 'fn'
        if idx >= 32 and pk == "p":
            if _HCM_RUN_SOLO.match(full) or _BT_FOOTNOTE.match(full):
                pk = "fn"
                changed = True
            elif (
                len(full) <= 72
                and full.endswith("...")
                and cur_heading_prefix
                and fold_vi(full).startswith(cur_heading_prefix[:16])
            ):
                pk = "fn"
                changed = True
            elif segs and _HCM_RUN_INLINE.match(segs[0]):
                cleaned0 = _HCM_RUN_INLINE.sub("", segs[0]).strip()
                if cleaned0:
                    segs = [cleaned0, *segs[1:]]
                    changed = True

        # Viết hoa chữ đầu cho đề mục chữ thường do font .VnTimeH
        if pk == "h" and segs and segs[0] and segs[0][0].islower():
            segs = [segs[0][0].upper() + segs[0][1:], *segs[1:]]
            changed = True

        item: dict = {"k": pk, "s": segs}
        if "l" in p:
            item["l"] = p["l"]
        new_paras.append(item)

    # Hợp nhất các tiêu đề 2-3 dòng liên tiếp bị cắt ngang trong PDF sách in
    merged_paras: list[dict] = []
    i = 0
    while i < len(new_paras):
        cur = new_paras[i]
        if cur.get("k") == "h" and i >= 30:
            parts = [" ".join(cur.get("s") or []).strip()]
            lvl = cur.get("l", 2)
            j = i + 1
            while (
                j < len(new_paras)
                and j - i < 4
                and new_paras[j].get("k") == "h"
                and new_paras[j].get("l") == lvl
                and len(parts[-1]) <= 68
                and not parts[-1].endswith((".", "!", "?"))
            ):
                nxt_t = " ".join(new_paras[j].get("s") or []).strip()
                if not nxt_t or len(nxt_t) > 75 or sum(len(x) for x in parts) + len(nxt_t) > 155:
                    break
                parts.append(nxt_t)
                j += 1
            if j > i + 1:
                joined = " ".join(parts).strip()
                merged_paras.append({"k": "h", "l": lvl, "s": [joined]})
                changed = True
                i = j
                continue
        merged_paras.append(cur)
        i += 1

    # Dựng lại danh sách mục lục chuẩn theo chỉ số đoạn mới
    new_chapters: list[dict] = []
    for pi, p in enumerate(merged_paras):
        if p.get("k") == "h":
            ht = " ".join(p.get("s") or []).strip()
            if ht:
                new_chapters.append({"title": ht[:120], "p": pi, "l": int(p.get("l") or 1)})

    old_chapters = content.get("chapters") or []
    if new_chapters != old_chapters:
        changed = True

    if not changed:
        return content, False

    total_chars = sum(sum(len(s) for s in (p.get("s") or [])) for p in merged_paras)
    return {"paragraphs": merged_paras, "chapters": new_chapters, "chars": total_chars}, True


# =====================================================================
# 4. PHÂN LOẠI HỌC THUẬT & BIÊN MỤC KHO SÁCH KHOA HỌC
# =====================================================================
def fold_vi(s: str) -> str:
    nfd = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn").replace("đ", "d").replace("Đ", "d").lower()


_DOC_CODE_RE = re.compile(
    r"\b(\d{1,4}(?:/\d{4})?[-/][A-ZĐ]{1,7}\d{0,2}(?:[-/][A-ZĐ0-9]{1,9})?)\b"
)
_PARTY_CODE_RE = re.compile(r"(?:[-/](?:TW|TƯ|BCSĐ|ĐU|ĐĐ)\b|[-/](?:NQ|CT|KL|QĐ|TB|KH|HD)[-/]TW\b)", re.I)
_DEFENSE_CODE_RE = re.compile(r"(?:[-/](?:BQP|QUTW|BTTM|TCCT|BCA|QĐND)\b)", re.I)
_PARTY_RE = re.compile(
    r"(?:\b(?:văn kiện đại hội|điều lệ đảng)\b"
    r"|\b(?:nghị quyết|chỉ thị|kết luận|quy định|quyết định|thông báo|kế hoạch|hướng dẫn)\b.{0,75}\b(?:trung ương|bộ chính trị|ban bí thư|ban chấp hành trung ương|đại hội đảng|của đảng)\b)",
    re.I,
)
_PARTY_FOLD_RE = re.compile(
    r"(?:\b(?:van kien dai hoi|dieu le dang)\b"
    r"|\b(?:nghi quyet|chi thi|ket luan|quy dinh|quyet dinh|thong bao|ke hoach|huong dan)\b.{0,75}\b(?:trung uong|bo chinh tri|ban bi thu|ban chap hanh trung uong|dai hoi dang|cua dang)\b)",
    re.I,
)
_DEFENSE_RE = re.compile(
    r"\b(bộ quốc phòng|quân đội|quân sự|quốc phòng|quân ủy trung ương|sĩ quan|quân nhân|dân quân tự vệ|bộ đội biên phòng|cảnh sát biển|điều lệnh|hậu cần quân đội|vận tải quân sự|bộ công an|công an nhân dân)\b",
    re.I,
)
_DEFENSE_FOLD_RE = re.compile(
    r"\b(bo quoc phong|quan doi|quan su|quoc phong|quan uy trung uong|si quan|quan nhan|dan quan tu ve|bo doi bien phong|canh sat bien|dieu lenh|bo cong an|cong an nhan dan)\b",
    re.I,
)
_LAW_RE = re.compile(
    r"\b(nghị quyết|nghị định|luật|bộ luật|thông tư|quyết định|chỉ thị|kết luận|hiến pháp|pháp lệnh|quy chế|quy định|lệnh của chủ tịch nước|nq[-/]|nđ[-/]|qđ[-/]|tt[-/]|ct[-/]|kl[-/])\b",
    re.I,
)
_LAW_FOLD_RE = re.compile(
    r"\b(nghi quyet|nghi dinh|bo luat|thong tu|quyet dinh|chi thi|ket luan|hien phap|phap lenh|quy che|lenh cua chu tich nuoc)\b",
    re.I,
)
_STUDY_RE = re.compile(
    r"\b(ôn thi|ôn tập|câu hỏi|bộ\s*\d+\s*câu|bài thi|nghị luận|đề cương|bài giảng|giáo trình|bài tập|trắc nghiệm|tài liệu ôn|bồi dưỡng|tóm tắt:)\b",
    re.I,
)
_STUDY_FOLD_RE = re.compile(
    r"\b(on thi|on tap|cau hoi|bo\s*\d+\s*cau|bai thi|nghi luan|de cuong|bai giang|giao trinh|bai tap|trac nghiem|tai lieu on|boi duong)\b",
    re.I,
)
_THEORY_RE = re.compile(
    r"\b(hồ chí minh toàn tập|mác\s*[-–]\s*lênin|tư tưởng hồ chí minh|chủ nghĩa xã hội|cnxh|lý luận chính trị|xây dựng đảng|tổng bí thư|tbt\s+npt|cương lĩnh)\b",
    re.I,
)
_THEORY_FOLD_RE = re.compile(
    r"\b(ho chi minh toan tap|mac\s*[-–]\s*lenin|tu tuong ho chi minh|chu nghia xa hoi|cnxh|ly luan chinh tri|xay dung dang|tong bi thu|tbt\s+npt)\b",
    re.I,
)
_BOOK_RE = re.compile(r"\b(sách|tiểu thuyết|truyện|hồi ký|tuyển tập|toàn tập|chuyên khảo|cẩm nang|tập\s+\d)\b", re.I)


def auto_category(title: str, ext: str = "", chars: int = 0, sample_text: str = "", code: str = "", issuer: str = "") -> str:
    t = (title or "").strip()
    ft = fold_vi(t)
    fs = fold_vi(sample_text[:2500]) if sample_text else ""
    c_up = (code or "").upper()
    # 1) Ưu tiên Kho Học tập · Ôn thi & Đề cương trước (ví dụ "Ôn thi Cao cấp Lý luận chính trị")
    if _STUDY_RE.search(t) or _STUDY_FOLD_RE.search(ft):
        return "study"
    # 2) Bộ Hồ Chí Minh Toàn tập -> Kho Lý luận · Kinh điển
    if "ho chi minh toan tap" in ft or "ho chi minh toan tap" in fs[:1600]:
        return "theory"
    # 3) Kho Quân sự · Quốc phòng – An ninh (Thông tư BQP, Quân ủy TW, chế độ Quân đội, Công an...)
    if _DEFENSE_CODE_RE.search(c_up) or _DEFENSE_CODE_RE.search(t.upper()) or _DEFENSE_RE.search(t) or _DEFENSE_FOLD_RE.search(ft):
        return "defense"
    # 4) Kho Văn kiện · Nghị quyết Đảng (Nghị quyết TW, Bộ Chính trị, Ban Bí thư, Chỉ thị/Kết luận/Quy định TW)
    if (
        issuer == "party"
        or _PARTY_CODE_RE.search(c_up)
        or _PARTY_CODE_RE.search(t.upper())
        or _PARTY_RE.search(t)
        or _PARTY_FOLD_RE.search(ft)
    ):
        return "party"
    # 5) Kho Luật · Chính sách Nhà nước (Luật Quốc hội, Nghị định Chính phủ, Quyết định Thủ tướng, Thông tư...)
    if issuer in ("na", "gov") or _LAW_RE.search(t) or _LAW_FOLD_RE.search(ft) or bool(c_up and ("/QH" in c_up or "/NĐ-" in c_up or "/ND-" in c_up or "/TT-" in c_up or "/QĐ-" in c_up)):
        return "law"
    # 6) Kho Lý luận · Kinh điển (tác phẩm lý luận CNXH, Mác-Lênin, Tư tưởng HCM, Tổng Bí thư...)
    if _THEORY_RE.search(t) or _THEORY_FOLD_RE.search(ft):
        return "theory"
    # 7) Kho Sách · Chuyên khảo hoặc Kho Bài viết · Tin tức
    e = (ext or "").lower().lstrip(".")
    if e in ("epub", "fb2") or chars >= 95_000 or _BOOK_RE.search(t) or re.search(r"\btap\s+\d{1,2}\b", ft):
        return "book"
    return "article"


def detect_doc_type(title: str, cat: str, code: str = "", ext: str = "", chars: int = 0) -> str:
    """Nhận diện nhãn loại hình tài liệu cụ thể (hiển thị trên thẻ sách & bìa sách)."""
    ft = fold_vi(title)
    c = (code or "").upper()
    if "ho chi minh toan tap" in ft:
        return "Bộ sách kinh điển"
    if cat == "party":
        if "nghi quyet" in ft or "-NQ/" in c:
            return "Nghị quyết Trung ương"
        if "chi thi" in ft or "-CT/" in c:
            return "Chỉ thị Trung ương"
        if "ket luan" in ft or "-KL/" in c:
            return "Kết luận Bộ Chính trị"
        if "quy dinh" in ft or "-QĐ/" in c or "-QD/" in c:
            return "Quy định Trung ương"
        if "thong bao" in ft or "-TB/" in c:
            return "Thông báo Trung ương"
        if "van kien" in ft:
            return "Văn kiện Đại hội"
        return "Văn kiện của Đảng"
    if cat == "defense":
        if "thong tu" in ft or "/TT-BQP" in c:
            return "Thông tư Quốc phòng"
        if "nghi dinh" in ft or "/NĐ-CP" in c:
            return "Nghị định Quốc phòng"
        if "luat" in ft or "/QH" in c:
            return "Luật Quốc phòng · An ninh"
        return "Quân sự · Quốc phòng"
    if cat == "law":
        if "hien phap" in ft:
            return "Hiến pháp"
        if "bo luat" in ft:
            return "Bộ luật"
        if "lenh cua chu tich nuoc" in ft:
            return "Lệnh Chủ tịch nước"
        if "luat" in ft or "/QH" in c:
            return "Luật Quốc hội"
        if "nghi dinh" in ft or "/NĐ-CP" in c or "/ND-CP" in c:
            return "Nghị định Chính phủ"
        if "thong tu" in ft or "/TT-" in c:
            return "Thông tư Bộ ngành"
        if "quyet dinh" in ft or "/QĐ-" in c or "/QD-" in c:
            return "Quyết định Thủ tướng" if "TTg" in (code or "") else "Quyết định"
        if "nghi quyet" in ft or "/NQ-" in c:
            return "Nghị quyết Quốc hội · CP"
        return "Văn bản pháp luật"
    if cat == "study":
        if "cao cap ly luan" in ft:
            return "Đề cương Cao cấp LLCT"
        if "giao trinh" in ft or "bai giang" in ft:
            return "Giáo trình · Bài giảng"
        if "tom tat" in ft:
            return "Bản tóm tắt AI"
        return "Đề cương · Ôn tập"
    if cat == "theory":
        return "Chuyên khảo Lý luận"
    if cat == "book":
        return "Sách điện tử" if ext in ("epub", "fb2") else "Sách · Chuyên khảo"
    if ext in ("jpg", "jpeg", "png", "webp"):
        return "Bản chụp tài liệu"
    if ext == "web":
        return "Bài báo · Thời sự"
    return "Bài viết · Tài liệu"


def _extract_doc_code(title: str, head_text: str = "") -> str:
    if "dự thảo" in (title or "").lower():
        m0 = _DOC_CODE_RE.search((title or "").upper())
        return m0.group(1) if m0 else ""
    for src in (title, head_text[:600]):
        m = _DOC_CODE_RE.search((src or "").upper())
        if m:
            code = m.group(1)
            # Bỏ qua số quyết định xuất bản nội bộ 299-QĐ/TW trên trang lót Hồ Chí Minh Toàn tập
            if code == "299-QĐ/TW" and "hồ chí minh toàn tập" in (head_text or "").lower():
                continue
            return code
    return ""


def _law_kind_subtitle(title: str, code: str, cat: str = "law") -> str:
    kind = detect_doc_type(title, cat, code)
    return f"Số hiệu: {code} · {kind}" if code else kind


def _has_vietnamese_diacritics(s: str) -> bool:
    return any(ord(c) > 127 and c.isalpha() for c in (s or ""))


def catalog_document(meta: dict, content: dict | None = None, auto_retitle: bool = True) -> dict:
    """Rút trích thông tin biên mục khoa học: cat, series, vol, code, sub, và chuẩn hóa tên sách."""
    out = dict(meta)
    title = str(out.get("title") or "").strip()
    ft = fold_vi(title)
    paras = (content or {}).get("paragraphs") or []
    head_lines = [" ".join(p.get("s") or []).strip() for p in paras[:65] if p.get("s")]
    head_text = "\n".join(head_lines)
    fhead = fold_vi(head_text)

    # 1) Nhận diện Bộ Hồ Chí Minh Toàn tập (15 tập) kể cả khi tên file chỉ ghi "TAP 10" hoặc "HO CHI MINH TOAN TAPTAP 3"
    is_hcm_tt = (
        "ho chi minh toan tap" in ft
        or "ho chi minh toan taptap" in ft
        or ("ho chi minh toan tap" in fhead[:1600] and bool(re.search(r"\btap\s*\d{1,2}\b", ft + " " + fhead[:1600])))
    )
    if is_hcm_tt:
        vol = 0
        # Tìm số tập từ tiêu đề trước ("TAP 10", "TAPTAP 3")
        mv = re.search(r"tap\s*(\d{1,2})\b", ft.replace("taptap", "tap tap"))
        if mv:
            vol = int(mv.group(1))
        if not vol:
            for pat in (
                r"loi gioi thieu tap\s+(\d{1,2})\b",
                r"ban thao tap\s+(\d{1,2})\b",
                r"\btap\s+(\d{1,2})\s+bo sach ho chi minh",
                r"(?:^|\n)\s*(\d{1,2})\s+(?:18|19)\d{2}\s*[-–]",
            ):
                m2 = re.search(pat, fhead[:3500])
                if m2:
                    vol = int(m2.group(1))
                    break
        # Tìm giai đoạn năm lịch sử của tập (ví dụ "1912 - 1924", hoặc "từ ngày 1-1-1953 đến ngày 21-7-1954")
        period = ""
        for ln in head_lines[:50]:
            mp = re.search(r"\b((?:18|19)\d{2})\s*[-–—]\s*((?:19|20)\d{2})\b", ln)
            if not mp:
                mp = re.search(r"từ\s+ngày\s+\d{1,2}[-/]\d{1,2}[-/]((?:18|19)\d{2})\s+đến\s+ngày\s+\d{1,2}[-/]\d{1,2}[-/]((?:19|20)\d{2})", ln, re.I)
            if mp:
                y1, y2 = int(mp.group(1)), int(mp.group(2))
                if 1890 <= y1 <= 1969 and y1 <= y2 <= 1975 and (y2 - y1) <= 35:
                    period = str(y1) if y1 == y2 else f"{y1}–{y2}"
                    break
        if not out.get("series_manual"):
            out["series"] = "Hồ Chí Minh Toàn tập"
        if vol:
            out["vol"] = vol
        if not out.get("cat_manual"):
            out["cat"] = "theory"
        out["dtype"] = "Bộ sách kinh điển"
        out["sub"] = (f"Giai đoạn {period} · " if period else "") + "NXB Chính trị quốc gia Sự thật"
        if auto_retitle and (not _has_vietnamese_diacritics(title) or re.fullmatch(r"tap\s*\d+", ft) or "taptap" in ft):
            if vol:
                out["title"] = f"Hồ Chí Minh Toàn tập — Tập {vol}" + (f" ({period})" if period else "")
            else:
                out["title"] = "Hồ Chí Minh Toàn tập"
        return out

    # 2) Nhận diện các Bộ sách nhiều tập tổng quát: "<Tên bộ sách> - Tập <N>" / "Quyển <N>"
    m_ser = re.match(r"^(.{4,90}?)\s*(?:[-–—:|,]\s*|\s+)(?:tập|tap|quyển|quyen|phần|phan)\s+(\d{1,3})\b", title, re.I)
    if m_ser and not out.get("series_manual"):
        base_series = m_ser.group(1).strip(" -–—:|,")
        if len(base_series) >= 4:
            out["series"] = base_series
            out["vol"] = int(m_ser.group(2))

    # 3) Phân loại Kho thông minh & rút trích số hiệu văn bản Đảng / Quân sự / Pháp luật
    chars = int(out.get("chars") or 0)
    issuer = str(out.get("issuer") or "")
    code_probe = _extract_doc_code(title, head_text)
    if not out.get("cat_manual") or out.get("auto_added"):
        prev_cat = out.get("cat") or ""
        auto_cat = auto_category(title, out.get("ext", ""), chars, head_text, code=code_probe, issuer=issuer)
        if out.get("auto_added") or not prev_cat or prev_cat in ("book", "article", "law") or auto_cat in ("party", "defense", "law", "study", "theory"):
            out["cat"] = auto_cat

    cat = out.get("cat") or "article"
    code = code_probe if cat in ("party", "defense", "law") else _extract_doc_code(title, "")
    if code:
        out["code"] = code
    elif cat not in ("party", "defense", "law"):
        out.pop("code", None)

    out["dtype"] = detect_doc_type(out.get("title", title), cat, code, str(out.get("ext") or ""), chars)

    # Tự động điều chỉnh Hồ sơ (series) cho văn bản tự động cập nhật theo đúng Kho thông minh mới
    if out.get("auto_added"):
        cur_ser = str(out.get("series") or "")
        auto_series_names = {
            "", "Văn bản mới của Đảng", "Luật & Nghị quyết Quốc hội mới",
            "Nghị định & Chính sách Chính phủ mới", "Văn bản Quốc phòng · Quân đội mới",
        }
        if cur_ser in auto_series_names:
            if cat == "defense":
                out["series"] = "Văn bản Quốc phòng · Quân đội mới"
            elif cat == "party":
                out["series"] = "Văn bản mới của Đảng"
            elif issuer == "na":
                out["series"] = "Luật & Nghị quyết Quốc hội mới"
            elif cat == "law":
                out["series"] = "Nghị định & Chính sách Chính phủ mới"

    # Làm đẹp tên sách IN HOA viết tắt kiểu "CNXH VÀ CON ĐƯỜNG ĐI LÊN CNXH CỦA TBT NPT"
    if auto_retitle and title.isupper() and len(title) >= 14:
        pretty_caps = re.sub(r"\bCỦA\s+TBT\s+NPT\b", "— Tổng Bí thư Nguyễn Phú Trọng", title)
        pretty_caps = _smart_sentence_case(pretty_caps)
        out["title"] = pretty_caps[:180]
        title = out["title"]
        ft = fold_vi(title)

    # 4) Khôi phục tiêu đề tiếng Việt có dấu cho file đặt tên không dấu (ví dụ "Bo 12 Cau On Thi Quan Ly Kinh Te-v2")
    if auto_retitle and not _has_vietnamese_diacritics(title) and len(title) >= 8 and head_lines:
        accented_heads = [ln for ln in head_lines[:6] if _has_vietnamese_diacritics(ln) and 10 <= len(ln) <= 130]
        if accented_heads:
            # Ghép tối đa 2 dòng tiêu đề đầu khớp từ khóa với tên file
            title_words = set(re.findall(r"[a-z0-9]{2,}", ft)) - {"v1", "v2", "v3", "final", "ban", "file"}
            scored = []
            for ln in accented_heads[:4]:
                lw = set(re.findall(r"[a-z0-9]{2,}", fold_vi(ln)))
                ov = len(title_words & lw)
                if ov >= 2:
                    scored.append((ov, ln))
            if scored:
                # Dựng tên gọn đẹp từ các dòng tiêu đề khớp
                picked = [ln.rstrip(".:;") for _, ln in scored[:2]]
                pretty = " — ".join(picked)
                if pretty.isupper():
                    # Chuyển chữ IN HOA toàn bộ thành chữ Hoa đầu câu tự nhiên, giữ viết tắt
                    pretty = _smart_sentence_case(pretty)
                out["title"] = pretty[:180]

    # 5) Tạo phụ đề biên mục khoa học (sub)
    if not out.get("sub") or (cat in ("party", "defense", "law") and not out.get("auto_added") and "Số hiệu:" in str(out.get("sub") or "")):
        if cat in ("party", "defense", "law"):
            out["sub"] = _law_kind_subtitle(out.get("title", title), code, cat)
        elif cat == "study":
            subj = next((ln for ln in head_lines[:4] if _has_vietnamese_diacritics(ln) and len(ln) <= 95), "")
            out["sub"] = _smart_sentence_case(subj) if subj and subj.isupper() else (subj or "Tài liệu học tập & ôn thi")
        elif cat == "theory":
            out["sub"] = "Tác phẩm Lý luận chính trị & Tư tưởng"
        else:
            ch_cnt = len((content or {}).get("chapters") or [])
            if ch_cnt >= 2:
                out["sub"] = f"{ch_cnt} mục lục / chương"

    return out


_KEEP_UPPER = {"XHCN", "CNXH", "ĐCSVN", "UBND", "HĐND", "MTTQ", "TW", "NQ", "NĐ", "QĐ", "TT", "QH", "GDP", "FDI", "WTO", "ASEAN", "AI", "TP", "HCM"}


def _smart_sentence_case(s: str) -> str:
    parts = re.split(r"(\s+|[—–\-:/(),.])", s.strip())
    out: list[str] = []
    cap_next = True
    for tok in parts:
        if not tok:
            continue
        if re.fullmatch(r"\s+", tok):
            out.append(tok)
            continue
        if tok in ("—", "–", ":", "."):
            out.append(tok)
            cap_next = True
            continue
        up = tok.upper()
        if up in _KEEP_UPPER or re.fullmatch(r"[IVX]{1,5}", up):
            out.append(up)
            cap_next = False
        elif tok.isalpha():
            low = tok.lower()
            out.append((low[0].upper() + low[1:]) if cap_next else low)
            cap_next = False
        else:
            out.append(tok)
            cap_next = False
    res = "".join(out)
    # Viết hoa một số danh từ riêng thông dụng
    for proper in (
        "Việt Nam", "Hồ Chí Minh", "Nguyễn Phú Trọng", "Tổng Bí thư", "Bộ Chính trị", "Ban Bí thư",
        "Trung ương", "Đảng", "Nhà nước", "Chính phủ", "Quốc hội", "Quân đội",
        "Cao cấp Lý luận Chính trị", "Quản lý kinh tế",
    ):
        res = re.sub(re.escape(proper), proper, res, flags=re.I)
    return res
