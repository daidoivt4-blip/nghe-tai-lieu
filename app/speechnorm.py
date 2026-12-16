"""Chuẩn hoá văn bản trước khi đưa cho AI đọc (chỉ ảnh hưởng giọng đọc, không đổi chữ hiển thị).

Mục tiêu: AI đọc tự nhiên như người, không đánh vần chữ viết tắt, đọc đúng số hiệu văn bản,
ngày tháng, số La Mã, bỏ ký hiệu trang trí.
"""
from __future__ import annotations

import re

# Chữ viết tắt hay gặp trong văn bản hành chính, chính trị, quân sự, kinh tế
ABBR: dict[str, str] = {
    "CHXHCNVN": "Cộng hòa xã hội chủ nghĩa Việt Nam",
    "CHXHCN": "Cộng hòa xã hội chủ nghĩa",
    "XHCN": "xã hội chủ nghĩa",
    "CNXH": "chủ nghĩa xã hội",
    "CNTB": "chủ nghĩa tư bản",
    "KTTT": "kinh tế thị trường",
    "QLNN": "quản lý nhà nước",
    "QLKT": "quản lý kinh tế",
    "KTNN": "kinh tế nhà nước",
    "KTTN": "kinh tế tư nhân",
    "DNNN": "doanh nghiệp nhà nước",
    "DNNVV": "doanh nghiệp nhỏ và vừa",
    "DN": "doanh nghiệp",
    "NSNN": "ngân sách nhà nước",
    "KT-XH": "kinh tế - xã hội",
    "KTXH": "kinh tế xã hội",
    "CNH-HĐH": "công nghiệp hóa, hiện đại hóa",
    "CNH, HĐH": "công nghiệp hóa, hiện đại hóa",
    "CNH": "công nghiệp hóa",
    "HĐH": "hiện đại hóa",
    "KH&CN": "khoa học và công nghệ",
    "KHCN": "khoa học công nghệ",
    "KH-CN": "khoa học - công nghệ",
    "ĐMST": "đổi mới sáng tạo",
    "CĐS": "chuyển đổi số",
    "NQ": "Nghị quyết",
    "NĐ": "Nghị định",
    "QĐ": "Quyết định",
    "TW": "Trung ương",
    "TƯ": "Trung ương",
    "T.Ư": "Trung ương",
    "BCHTW": "Ban Chấp hành Trung ương",
    "BCH": "Ban Chấp hành",
    "BCT": "Bộ Chính trị",
    "BBT": "Ban Bí thư",
    "UBTVQH": "Ủy ban Thường vụ Quốc hội",
    "QH": "Quốc hội",
    "CP": "Chính phủ",
    "TTg": "Thủ tướng",
    "UBND": "Ủy ban nhân dân",
    "HĐND": "Hội đồng nhân dân",
    "CQĐP": "chính quyền địa phương",
    "ĐVHC": "đơn vị hành chính",
    "HTCT": "hệ thống chính trị",
    "MTTQ": "Mặt trận Tổ quốc",
    "CTQG": "Chính trị quốc gia",
    "ĐCSVN": "Đảng Cộng sản Việt Nam",
    "ĐCS": "Đảng Cộng sản",
    "QĐNDVN": "Quân đội nhân dân Việt Nam",
    "QĐND": "Quân đội nhân dân",
    "CAND": "Công an nhân dân",
    "LLVT": "lực lượng vũ trang",
    "QP-AN": "quốc phòng - an ninh",
    "QPAN": "quốc phòng an ninh",
    "ANQP": "an ninh quốc phòng",
    "QP": "quốc phòng",
    "BQP": "Bộ Quốc phòng",
    "BTL": "Bộ Tư lệnh",
    "QK": "Quân khu",
    "CBCC": "cán bộ, công chức",
    "CBCCVC": "cán bộ, công chức, viên chức",
    "PCTN": "phòng, chống tham nhũng",
    "CCHC": "cải cách hành chính",
    "TTHC": "thủ tục hành chính",
    "VN": "Việt Nam",
    "TP.HCM": "Thành phố Hồ Chí Minh",
    "TP. HCM": "Thành phố Hồ Chí Minh",
    "TPHCM": "Thành phố Hồ Chí Minh",
    "Tp.HCM": "Thành phố Hồ Chí Minh",
    "HCM": "Hồ Chí Minh",
    "TP.": "thành phố",
    "Tp.": "thành phố",
    "v.v.": "vân vân.",
    "v.v": "vân vân",
    "PGS.TS.": "Phó giáo sư, Tiến sĩ",
    "PGS.TS": "Phó giáo sư, Tiến sĩ",
    "PGS.": "Phó giáo sư",
    "GS.TS.": "Giáo sư, Tiến sĩ",
    "GS.TS": "Giáo sư, Tiến sĩ",
    "GS.": "Giáo sư",
    "TS.": "Tiến sĩ",
    "ThS.": "Thạc sĩ",
    "NXB": "Nhà xuất bản",
    "Nxb.": "Nhà xuất bản",
    "Nxb": "Nhà xuất bản",
    "Sđd": "sách đã dẫn",
    "tr.": "trang",
}

_WORD = r"0-9A-Za-zÀ-ỹĐđ"
# Sắp xếp dài trước để "CHXHCNVN" khớp trước "XHCN"
_ABBR_RE = re.compile(
    "|".join(
        rf"(?<![{_WORD}]){re.escape(k)}" + (rf"(?![{_WORD}])" if k[-1].isalnum() else "")
        for k in sorted(ABBR, key=len, reverse=True)
    )
)

_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def roman_to_int(s: str) -> int | None:
    s = s.upper()
    if not s or any(ch not in _ROMAN for ch in s):
        return None
    total, prev = 0, 0
    for ch in reversed(s):
        v = _ROMAN[ch]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total if 0 < total < 400 else None


_ROMAN_AFTER = re.compile(
    r"\b(Đại hội|ĐH|Đại Hội|đại hội|khóa|khoá|Khóa|Khoá|KHÓA|Chương|CHƯƠNG|Phần|PHẦN|thế kỷ|Thế kỷ|THẾ KỶ|"
    r"Hội nghị Trung ương|quý|Quý|QUÝ|Mục|MỤC|Tập|TẬP|Bài|BÀI|Điều|ĐIỀU|lần thứ|Lần thứ)\s+([IVXLC]{1,6})\b"
)
_LEAD_ROMAN = re.compile(r"^\s*([IVXLC]{1,5})\s*[.)\-–:]\s+")
_DATE = re.compile(r"\b(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})\b")
_MONTH_YEAR = re.compile(r"\b(tháng|Tháng|THÁNG)\s+(\d{1,2})\s*/\s*(\d{4})\b")
_DOCNO_QH = re.compile(r"\b(\d+)\s*/\s*(\d{4})\s*/\s*QH\s*(\d+)\b")
_DOC_TYPES = {"NQ": "Nghị quyết", "NĐ": "Nghị định", "QĐ": "Quyết định", "CT": "Chỉ thị", "KL": "Kết luận",
              "TB": "Thông báo", "HD": "Hướng dẫn", "QC": "Quy chế", "QĐi": "Quy định", "TT": "Thông tư"}
_ISSUERS = {"TW": "Trung ương", "TƯ": "Trung ương", "CP": "Chính phủ", "TTg": "Thủ tướng Chính phủ",
            "BCT": "Bộ Chính trị", "BBT": "Ban Bí thư", "BQP": "Bộ Quốc phòng", "QH": "Quốc hội",
            "UBTVQH": "Ủy ban Thường vụ Quốc hội", "BTC": "Bộ Tài chính", "BNV": "Bộ Nội vụ"}
# "NQ 79-NQ/TW", "29/NQ-CP", "22/2021/NĐ-CP"
_DOC_SIGN = re.compile(
    r"(?:\b(NQ|NĐ|QĐ|CT|KL|TT|Nghị quyết|Nghị định|Quyết định|Chỉ thị|Kết luận|Thông tư|Quy định|Hướng dẫn)\s+(?:số\s+)?)?"
    r"\b(\d+)(?:\s*/\s*(\d{4}))?\s*[/-]\s*(NQ|NĐ|QĐi|QĐ|CT|KL|TB|HD|QC|TT)"
    r"\s*[-/]\s*(TW|TƯ|CP|TTg|BCT|BBT|BQP|UBTVQH|QH|BTC|BNV)(\d*)\b"
)


def _doc_sign(m: re.Match) -> str:
    out = f"{_DOC_TYPES.get(m.group(4), m.group(4))} số {m.group(2)}"
    if m.group(3):
        out += f" năm {m.group(3)}"
    out += f" của {_ISSUERS.get(m.group(5), m.group(5))}"
    if m.group(6):
        out += f" khóa {m.group(6)}"
    return out

_DOCNO = re.compile(r"\b(\d+)\s*/\s*(\d{4})\b(?!\s*/)")
_QH_KHOA = re.compile(r"\bQH\s?(\d{1,2})\b")
_DIEU = re.compile(r"\bĐ\.\s?(\d+)")
_KHOAN = re.compile(r"\bK\.\s?(\d+)")
_SYMBOLS = re.compile(r"\s*[★☆✓✔✗✘❖◆◇■□▪▫●○◦•►▶◀➢➤➔✦✧✪✱❶❷❸❹❺❻❼❽❾❿]+\s*")
_ARROWS = re.compile(r"\s*(?:→|⇒|=>|⟶|➝|➜|->)\s*")
_SLASH_WORDS = re.compile(rf"(?<=[{_WORD}])\s*/\s*(?=[{_WORD}])")
_HYPHEN_NUM_WORD = re.compile(r"(?<=\d)-(?=[A-Za-zÀ-ỹĐđ])")
_PLUS = re.compile(r"\s\+\s")


def _is_vietnamese(s: str) -> bool:
    return bool(re.search(r"[ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ]", s.lower()))


def _sentence_case(s: str) -> str:
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 10:
        return s
    upper = sum(c.isupper() for c in letters)
    if upper / len(letters) < 0.8:
        return s
    low = s.lower()
    return low[:1].upper() + low[1:]


def normalize_for_speech(text: str, lang: str = "vi") -> str:
    s = text
    s = _SYMBOLS.sub(", ", s)
    if lang != "vi":
        s = _ARROWS.sub(", ", s)
        return re.sub(r"\s*,\s*,", ",", s).strip(" ,")
    # chữ in hoa toàn bộ -> chữ thường để AI không đánh vần (giữ chữ viết tắt bằng cách xử lý viết tắt trước)
    # 1) ngày tháng
    s = _DATE.sub(lambda m: f"ngày {int(m.group(1))} tháng {int(m.group(2))} năm {m.group(3)}", s)
    s = _MONTH_YEAR.sub(lambda m: f"{m.group(1)} {int(m.group(2))} năm {m.group(3)}", s)
    # 2) số hiệu văn bản: 79-NQ/TW -> Nghị quyết số 79 của Trung ương; 68/2025/QH15 -> ...
    s = _DOC_SIGN.sub(_doc_sign, s)
    s = _DOCNO_QH.sub(lambda m: f"số {m.group(1)} năm {m.group(2)} của Quốc hội khóa {m.group(3)}", s)
    s = _QH_KHOA.sub(lambda m: f"Quốc hội khóa {m.group(1)}", s)
    s = _DIEU.sub(lambda m: f"Điều {m.group(1)}", s)
    s = _KHOAN.sub(lambda m: f"khoản {m.group(1)}", s)
    # 3) số La Mã
    s = _ROMAN_AFTER.sub(lambda m: f"{'Đại hội' if m.group(1) == 'ĐH' else m.group(1)} {roman_to_int(m.group(2)) or m.group(2)}", s)
    lead = _LEAD_ROMAN.match(s)
    if lead and roman_to_int(lead.group(1)):
        s = f"{roman_to_int(lead.group(1))}. " + s[lead.end():]
    # 4) chữ viết tắt
    s = _ABBR_RE.sub(lambda m: ABBR[m.group(0)], s)
    # 5) 57/2024 -> số 57 năm 2024 (sau khi đã xử lý ngày tháng)
    s = _DOCNO.sub(lambda m: f"{m.group(1)} năm {m.group(2)}", s)
    # 6) ký hiệu
    s = _ARROWS.sub(" dẫn đến ", s)
    s = s.replace("&", " và ")
    s = _PLUS.sub(" cộng ", s)
    s = _HYPHEN_NUM_WORD.sub(" ", s)
    s = _SLASH_WORDS.sub(" ", s)
    s = _sentence_case(s)
    s = re.sub(r"\s*,\s*(,\s*)+", ", ", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" ,")


def prepare(text: str, voice: str) -> str:
    return normalize_for_speech(text, "vi" if voice.startswith("vi-") else "en")
