"""Chuẩn hoá văn bản trước khi đưa cho AI đọc (chỉ ảnh hưởng giọng đọc, không đổi chữ hiển thị).

Mục tiêu: AI đọc tự nhiên, đúng ngữ điệu như phát thanh viên / người đọc sách nói:
- Không đánh vần sai chữ viết tắt hành chính, chính trị, pháp luật, kinh tế, quân sự
- Đọc đúng số hiệu nghị quyết/luật/nghị định, ngày tháng, giai đoạn năm, số La Mã liệt kê
- Đọc tự nhiên các ký hiệu toán học (%, ~, ≤, ≥, >, <, ±), đơn vị (/năm, km/h, USD...), bảng tóm tắt
- Lược bỏ ký hiệu chú thích tiếng Anh dư thừa trong ngoặc đơn ngay sau cụm tiếng Việt đã giải nghĩa
"""
from __future__ import annotations

import re

# 1. Cụm viết tắt ghép có dấu nối (-, –, —, &) — chấp nhận cả khoảng trắng quanh dấu nối
_COMPOUND_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bKT\s*[-–—]\s*XH\b"), "kinh tế, xã hội"),
    (re.compile(r"\bVH\s*[-–—]\s*XH\b"), "văn hóa, xã hội"),
    (re.compile(r"\bCNH\s*(?:[-–—]|,\s*)\s*HĐH\b"), "công nghiệp hóa, hiện đại hóa"),
    (re.compile(r"\bQP\s*[-–—]\s*AN\b"), "quốc phòng, an ninh"),
    (re.compile(r"\bAN\s*[-–—]\s*QP\b"), "an ninh, quốc phòng"),
    (re.compile(r"\bKH\s*(?:[-–—&]|và)\s*CN\b"), "khoa học và công nghệ"),
    (re.compile(r"\bKH\s*&\s*ĐT\b"), "kế hoạch và đầu tư"),
    (re.compile(r"\bGD\s*(?:[-–—&]|và)\s*ĐT\b"), "giáo dục và đào tạo"),
    (re.compile(r"\bNN\s*&\s*PTNT\b"), "nông nghiệp và phát triển nông thôn"),
    (re.compile(r"\bTN\s*&\s*MT\b"), "tài nguyên và môi trường"),
    (re.compile(r"\bTT\s*&\s*TT\b"), "thông tin và truyền thông"),
    (re.compile(r"\bVH\s*[-–—,\s]+TT\s*(?:[-–—&]|và)\s*DL\b"), "văn hóa, thể thao và du lịch"),
    (re.compile(r"\bLĐ\s*[-–—,\s]+TB\s*(?:[-–—&]|và)\s*XH\b"), "lao động, thương binh và xã hội"),
    (re.compile(r"\bKT\s*[-–—]\s*DS\b"), "kinh tế, dân sự"),
    (re.compile(r"\bPK\s*[-–—]\s*KQ\b"), "Phòng không, Không quân"),
    (re.compile(r"\btỉnh\s*[/,]\s*TP\b"), "tỉnh, thành phố"),
    (re.compile(r"\bthuế\s+VAT\b", re.I), "thuế giá trị gia tăng"),
    (re.compile(r"\bGDP\s*/\s*người\b"), "GDP bình quân đầu người"),
    # Bỏ chú thích viết tắt tiếng Anh trong ngoặc khi ngay trước đó đã viết đầy đủ tiếng Việt
    (re.compile(r"(nghiên cứu(?:\s*(?:[-–—,&]|và)\s*)?phát triển)\s*\(\s*R\s*&\s*D\s*\)", re.I), r"\1"),
    (re.compile(r"(hợp tác công\s*[-–—]?\s*tư|đối tác công\s*[-–—]?\s*tư)(?:\s*\(\s*PPP\s*\))?", re.I), "hợp tác công tư"),
    (re.compile(r"(đánh giá tác động[^()]{0,35}?)\s*\(\s*PIA\s*\)", re.I), r"\1"),
    (re.compile(r"(kho bạc[^()]{0,25}?)\s*\(\s*TABMIS\s*\)", re.I), r"\1"),
    (re.compile(r"(năng suất nhân tố tổng hợp)\s*\(\s*TFP\s*\)", re.I), r"\1"),
    (re.compile(r"(trí tuệ nhân tạo)\s*\(\s*AI\s*\)", re.I), r"\1"),
]

# 2. Chữ viết tắt đơn lẻ trong văn bản hành chính, chính trị, pháp luật, kinh tế, quân sự
ABBR: dict[str, str] = {
    # Quốc hiệu, chính trị, Đảng, Nhà nước
    "CHXHCNVN": "Cộng hòa xã hội chủ nghĩa Việt Nam",
    "CHXHCN": "Cộng hòa xã hội chủ nghĩa",
    "XHCN": "xã hội chủ nghĩa",
    "CNXH": "chủ nghĩa xã hội",
    "CNTB": "chủ nghĩa tư bản",
    "CNĐQ": "chủ nghĩa đế quốc",
    "CNMLN": "chủ nghĩa Mác - Lênin",
    "ĐCSVN": "Đảng Cộng sản Việt Nam",
    "ĐCS": "Đảng Cộng sản",
    "TBT": "Tổng Bí thư",
    "CTN": "Chủ tịch nước",
    "TTg": "Thủ tướng",
    "BCHTW": "Ban Chấp hành Trung ương",
    "BCH": "Ban Chấp hành",
    "BCT": "Bộ Chính trị",
    "BBT": "Ban Bí thư",
    "UBKT": "Ủy ban Kiểm tra",
    "UBKTTW": "Ủy ban Kiểm tra Trung ương",
    "TW": "Trung ương",
    "TƯ": "Trung ương",
    "T.Ư": "Trung ương",
    "UBTVQH": "Ủy ban Thường vụ Quốc hội",
    "ĐBQH": "đại biểu Quốc hội",
    "QH": "Quốc hội",
    "CP": "Chính phủ",
    "TTCP": "Thanh tra Chính phủ",
    "VPCP": "Văn phòng Chính phủ",
    "TCCP": "Tổ chức Chính phủ",
    "TCCQĐP": "Tổ chức chính quyền địa phương",
    "CQĐP": "chính quyền địa phương",
    "UBND": "Ủy ban nhân dân",
    "HĐND": "Hội đồng nhân dân",
    "TANDTC": "Tòa án nhân dân tối cao",
    "TAND": "Tòa án nhân dân",
    "VKSNDTC": "Viện kiểm sát nhân dân tối cao",
    "VKSND": "Viện kiểm sát nhân dân",
    "MTTQVN": "Mặt trận Tổ quốc Việt Nam",
    "MTTQ": "Mặt trận Tổ quốc",
    "HTCT": "hệ thống chính trị",
    "CTQG": "Chính trị quốc gia",
    "ĐVHC": "đơn vị hành chính",
    "ĐVSNCL": "đơn vị sự nghiệp công lập",
    "ĐVSN": "đơn vị sự nghiệp",
    "CBCCVC": "cán bộ, công chức, viên chức",
    "CBCC": "cán bộ, công chức",
    "CCHC": "cải cách hành chính",
    "TTHC": "thủ tục hành chính",
    "PCTN": "phòng, chống tham nhũng",
    # Quân đội, Công an, Quốc phòng - An ninh
    "QĐNDVN": "Quân đội nhân dân Việt Nam",
    "QĐND": "Quân đội nhân dân",
    "CAND": "Công an nhân dân",
    "QUTW": "Quân ủy Trung ương",
    "BQP": "Bộ Quốc phòng",
    "BCA": "Bộ Công an",
    "TCCT": "Tổng cục Chính trị",
    "BTTM": "Bộ Tổng Tham mưu",
    "BTL": "Bộ Tư lệnh",
    "BĐBP": "Bộ đội Biên phòng",
    "CSB": "Cảnh sát biển",
    "LLVT": "lực lượng vũ trang",
    "QPAN": "quốc phòng, an ninh",
    "ANQP": "an ninh, quốc phòng",
    "QP": "quốc phòng",
    "CNQP": "công nghiệp quốc phòng",
    "SSCĐ": "sẵn sàng chiến đấu",
    "QK": "Quân khu",
    "PCCC": "phòng cháy, chữa cháy",
    "CNCH": "cứu nạn, cứu hộ",
    "ATGT": "an toàn giao thông",
    "ANTT": "an ninh trật tự",
    "ATTP": "an toàn thực phẩm",
    # Kinh tế, Tài chính, Khoa học - Công nghệ, Xã hội
    "KTTT": "kinh tế thị trường",
    "QLNN": "quản lý nhà nước",
    "QLKT": "quản lý kinh tế",
    "KTNN": "kinh tế nhà nước",
    "KTTN": "kinh tế tư nhân",
    "KTTTĐHXHCN": "kinh tế thị trường định hướng xã hội chủ nghĩa",
    "DNNN": "doanh nghiệp nhà nước",
    "DNNVV": "doanh nghiệp nhỏ và vừa",
    "DN": "doanh nghiệp",
    "HTX": "hợp tác xã",
    "TCTD": "tổ chức tín dụng",
    "NHNN": "Ngân hàng Nhà nước",
    "NSNN": "ngân sách nhà nước",
    "NSTW": "ngân sách trung ương",
    "NSĐP": "ngân sách địa phương",
    "ĐTC": "đầu tư công",
    "XDCB": "xây dựng cơ bản",
    "GPMB": "giải phóng mặt bằng",
    "CSHT": "cơ sở hạ tầng",
    "KCHT": "kết cấu hạ tầng",
    "KCN": "khu công nghiệp",
    "KKT": "khu kinh tế",
    "KCNC": "khu công nghệ cao",
    "KTXH": "kinh tế, xã hội",
    "CNH": "công nghiệp hóa",
    "HĐH": "hiện đại hóa",
    "KHCN": "khoa học công nghệ",
    "ĐMST": "đổi mới sáng tạo",
    "CĐS": "chuyển đổi số",
    "TMĐT": "thương mại điện tử",
    "CSDL": "cơ sở dữ liệu",
    "BHXH": "bảo hiểm xã hội",
    "BHYT": "bảo hiểm y tế",
    "BHTN": "bảo hiểm thất nghiệp",
    "NLĐ": "người lao động",
    "GTVT": "giao thông vận tải",
    "CNTT": "công nghệ thông tin",
    "BĐS": "bất động sản",
    "TNHH": "trách nhiệm hữu hạn",
    "CTCP": "công ty cổ phần",
    "HĐQT": "Hội đồng quản trị",
    "LHQ": "Liên hợp quốc",
    "ĐBSCL": "Đồng bằng sông Cửu Long",
    "ĐBSH": "Đồng bằng sông Hồng",
    "TDMNPB": "Trung du và miền núi phía Bắc",
    "KTĐN": "kinh tế đối ngoại",
    "TCNH": "tài chính ngân hàng",
    "TTCK": "thị trường chứng khoán",
    "FDI": "đầu tư trực tiếp nước ngoài",
    # Loại văn bản, địa danh, học hàm, xuất bản
    "NQ": "Nghị quyết",
    "NĐ": "Nghị định",
    "QĐ": "Quyết định",
    "TT": "Thông tư",
    "VN": "Việt Nam",
    "ĐNA": "Đông Nam Á",
    "TP.HCM": "Thành phố Hồ Chí Minh",
    "TP. HCM": "Thành phố Hồ Chí Minh",
    "TPHCM": "Thành phố Hồ Chí Minh",
    "Tp.HCM": "Thành phố Hồ Chí Minh",
    "HCM": "Hồ Chí Minh",
    "HN": "Hà Nội",
    "TP.": "thành phố",
    "Tp.": "thành phố",
    "TP": "thành phố",
    "STT": "Số thứ tự",
    "v.v...": "vân vân.",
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
    "BS.": "Bác sĩ",
    "KS.": "Kỹ sư",
    "NXB": "Nhà xuất bản",
    "Nxb.": "Nhà xuất bản",
    "Nxb": "Nhà xuất bản",
    "Sđd": "sách đã dẫn",
    "tr.": "trang",
    # Thuật ngữ / viết tắt quốc tế mà bộ đọc tiếng Việt hay đọc sai thành từ đơn
    "USD": "đô la Mỹ",
    "R&D": "nghiên cứu và phát triển",
    "ODA": "ô-đi-ây",
    "AI": "ây-ai",
    "ESG": "i-ét-gi",
    "IMF": "ai-em-ép",
    "ROE": "rờ-ô-e",
    "ROA": "rờ-ô-a",
    "PIA": "pi-ai-ây",
    "SCIC": "ét-xi-ai-xi",
    "VAT": "vê-a-tê",
}

_WORD = r"0-9A-Za-zÀ-ỹĐđ"
_ABBR_RE = re.compile(
    "|".join(
        rf"(?<![{_WORD}]){re.escape(k)}" + (rf"(?![{_WORD}])" if k[-1].isalnum() else "")
        for k in sorted(ABBR, key=len, reverse=True)
    )
)

_CUSTOM_ABBR: dict[str, str] = {}
_CUSTOM_RE: re.Pattern | None = None


def set_custom_abbr(mapping: dict[str, str] | None) -> dict[str, str]:
    """Cập nhật từ điển viết tắt / phát âm riêng của người dùng."""
    global _CUSTOM_ABBR, _CUSTOM_RE
    cleaned: dict[str, str] = {}
    for k, v in (mapping or {}).items():
        kk = str(k).strip()[:60]
        vv = str(v).strip()[:160]
        if kk and vv:
            cleaned[kk] = vv
    _CUSTOM_ABBR = cleaned
    if cleaned:
        _CUSTOM_RE = re.compile(
            "|".join(
                rf"(?<![{_WORD}]){re.escape(k)}" + (rf"(?![{_WORD}])" if k[-1].isalnum() else "")
                for k in sorted(cleaned, key=len, reverse=True)
            )
        )
    else:
        _CUSTOM_RE = None
    return dict(_CUSTOM_ABBR)


def get_custom_abbr() -> dict[str, str]:
    return dict(_CUSTOM_ABBR)

# Viết tắt ngắn 2 chữ (XH, KT, NN, NS) — chỉ mở rộng khi đi cùng từ ngữ cảnh rõ nghĩa
_CTX_SHORT: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(công bằng|an sinh|phát triển|trật tự|đời sống|nguồn lực|đầu tư|tiến bộ|phúc lợi|bảo trợ|ổn định|văn hóa)\s+XH\b", re.I), r"\1 xã hội"),
    (re.compile(r"\b(phát triển|tăng trưởng|quản lý|cơ cấu|hội nhập|ổn định|liên kết|khu vực)\s+KT\b", re.I), r"\1 kinh tế"),
    (re.compile(r"\b(quản lý|bộ máy|cơ quan|ngân sách|tài sản|vốn|doanh nghiệp|kinh tế|chính quyền|cán bộ)\s+NN\b", re.I), r"\1 nhà nước"),
    (re.compile(r"\b(thu|chi|cân đối|bội chi|dự toán|quyết toán|phân bổ|nguồn)\s+NS\b", re.I), r"\1 ngân sách"),
]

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


# Chuỗi số La Mã sau danh từ chỉ thứ tự: "Đại hội IX, XI, XII, XIII", "khóa XII, XIII", "thế kỷ XXI"
_ROMAN_HEAD = (
    r"Đại hội|ĐH|Đại Hội|đại hội|khóa|khoá|Khóa|Khoá|KHÓA|Chương|CHƯƠNG|Phần|PHẦN|"
    r"thế kỷ|Thế kỷ|THẾ KỶ|Hội nghị Trung ương|Hội nghị|quý|Quý|QUÝ|Mục|MỤC|Tập|TẬP|"
    r"Bài|BÀI|Điều|ĐIỀU|lần thứ|Lần thứ|Cấp|cấp"
)
_ROMAN_LIST = re.compile(
    rf"\b({_ROMAN_HEAD})\s+([IVXLC]{{1,6}}(?:\s*(?:,|[-–—]|và|đến)\s*[IVXLC]{{1,6}})*)\b"
)
_ROMAN_TOKEN = re.compile(r"\b[IVXLC]{1,6}\b")
_LEAD_ROMAN = re.compile(r"^\s*([IVXLC]{1,5})\s*[.)\-–—:]\s+")


def _expand_roman_list(m: re.Match) -> str:
    head = "Đại hội" if m.group(1) == "ĐH" else m.group(1)
    seq = _ROMAN_TOKEN.sub(lambda r: str(roman_to_int(r.group(0)) or r.group(0)), m.group(2))
    seq = re.sub(r"(\d+)\s*[-–—]\s*(\d+)", r"\1 đến \2", seq)
    return f"{head} {seq}"


# Ngày tháng (tránh lặp "ngày ngày" nếu văn bản đã có chữ "ngày" đứng trước)
_DATE = re.compile(r"(?:\b(ngày|Ngày|NGÀY)\s+)?\b(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})\b")
_MONTH_YEAR = re.compile(r"\b(tháng|Tháng|THÁNG)\s+(\d{1,2})\s*/\s*(\d{4})\b")
_QUARTER_YEAR = re.compile(r"\b(quý|Quý|QUÝ)\s+([1-4]|[IV]{1,3})\s*/\s*(\d{4})\b")

# Số hiệu văn bản
_DOCNO_QH = re.compile(r"(?:\bsố\s+)?\b(\d+)\s*/\s*(\d{4})\s*/\s*(?:NĐ-|NQ-|TT-|QĐ-)?QH\s*(\d+)\b")
_DOC_TYPES = {
    "NQ": "Nghị quyết", "NĐ": "Nghị định", "QĐ": "Quyết định", "CT": "Chỉ thị",
    "KL": "Kết luận", "TB": "Thông báo", "HD": "Hướng dẫn", "QC": "Quy chế",
    "QĐi": "Quy định", "TT": "Thông tư", "KH": "Kế hoạch", "BC": "Báo cáo",
}
_ISSUERS = {
    "TW": "Trung ương", "TƯ": "Trung ương", "QUTW": "Quân ủy Trung ương",
    "CP": "Chính phủ", "TTg": "Thủ tướng Chính phủ", "VPCP": "Văn phòng Chính phủ",
    "BCT": "Bộ Chính trị", "BBT": "Ban Bí thư", "UBKT": "Ủy ban Kiểm tra Trung ương",
    "BQP": "Bộ Quốc phòng", "BCA": "Bộ Công an", "BTC": "Bộ Tài chính",
    "BNV": "Bộ Nội vụ", "BTP": "Bộ Tư pháp", "BKHĐT": "Bộ Kế hoạch và Đầu tư",
    "NHNN": "Ngân hàng Nhà nước", "BTNMT": "Bộ Tài nguyên và Môi trường",
    "BGTVT": "Bộ Giao thông vận tải", "BGDĐT": "Bộ Giáo dục và Đào tạo",
    "BYT": "Bộ Y tế", "BTTTT": "Bộ Thông tin và Truyền thông",
    "QH": "Quốc hội", "UBTVQH": "Ủy ban Thường vụ Quốc hội",
    "TANDTC": "Tòa án nhân dân tối cao", "VKSNDTC": "Viện kiểm sát nhân dân tối cao",
}
_ISSUER_ALT = "|".join(sorted(_ISSUERS, key=len, reverse=True))
_DOCTYPE_ALT = "|".join(sorted(_DOC_TYPES, key=len, reverse=True))
_DOC_SIGN = re.compile(
    rf"(?:\b(?:{_DOCTYPE_ALT}|Nghị quyết|Nghị định|Quyết định|Chỉ thị|Kết luận|Thông tư|Quy định|Hướng dẫn|Kế hoạch|Báo cáo)\s+(?:số\s+)?)?"
    rf"\b(\d+)(?:\s*/\s*(\d{{4}}))?\s*[/-]\s*({_DOCTYPE_ALT})"
    rf"\s*[-/]\s*({_ISSUER_ALT})(\d*)\b"
)
_DOCNO = re.compile(r"\b(\d+)\s*/\s*((?:19|20)\d{2})\b(?!\s*/)")
_QH_KHOA = re.compile(r"\bQH\s?(\d{1,2})\b")
_DIEU = re.compile(r"\bĐ\.\s?(\d+)")
_KHOAN = re.compile(r"\bK\.\s?(\d+)")


def _doc_sign(m: re.Match) -> str:
    dtype, issuer = m.group(3), m.group(4)
    # Thông tư "TT-BCT" là Bộ Công Thương; Nghị quyết/Chỉ thị/Kết luận "-BCT" là Bộ Chính trị
    issuer_name = "Bộ Công Thương" if (dtype == "TT" and issuer == "BCT") else _ISSUERS.get(issuer, issuer)
    out = f"{_DOC_TYPES.get(dtype, dtype)} số {m.group(1)}"
    if m.group(2):
        out += f" năm {m.group(2)}"
    out += f" của {issuer_name}"
    if m.group(5):
        out += f" khóa {m.group(5)}"
    return out


# Ký hiệu toán học, khoảng số, đơn vị
_APPROX = re.compile(r"(?<!khoảng\s)(?<!ước\s)[~≈]\s*(?=\d)")
_APPROX_DUP = re.compile(r"(?<=\bkhoảng\s)[~≈]\s*(?=\d)")
_LE = re.compile(r"≤\s*(?=\d)")
_GE = re.compile(r"≥\s*(?=\d)")
_GT = re.compile(r"(?<![=\-])>\s*(?=\d)")
_LT = re.compile(r"(?<![=\-])<\s*(?=\d)")
_PM = re.compile(r"±\s*(?=\d)")

_PCT_RANGE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*[–—\-]\s*(\d+(?:[.,]\d+)?)\s*%")
_YEAR_RANGE = re.compile(r"\b((?:19|20)\d{2})\s*[–—\-]\s*((?:19|20)\d{2})\b")
_NUM_ENDASH = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*[–—]\s*(\d+(?:[.,]\d+)?)\b")
_PCT_PER = re.compile(r"(\d)\s*%\s*/\s*(năm|tháng|quý|tuần|ngày)\b", re.I)
_PCT = re.compile(r"(\d)\s*%")
_PERMILLE = re.compile(r"(\d)\s*‰")
_UNIT_PER_TIME = re.compile(
    r"\b(lần|lượt|người|hộ|ca|vụ|buổi|tiết|giờ|ngày|triệu|tỷ|nghìn|đồng|USD|đô la Mỹ|tấn|kg)\s*/\s*(năm|tháng|quý|tuần|ngày|người|hộ|ha)\b",
    re.I,
)
_TECH_UNITS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?<=\d)\s*km/h\b"), " ki-lô-mét trên giờ"),
    (re.compile(r"(?<=\d)\s*(?:km2|km²)\b"), " ki-lô-mét vuông"),
    (re.compile(r"(?<=\d)\s*(?:m2|m²)\b"), " mét vuông"),
    (re.compile(r"(?<=\d)\s*(?:m3|m³)\b"), " mét khối"),
    (re.compile(r"(?<=\d)\s*°C\b"), " độ C"),
]

# Ký hiệu trang trí, dấu gạch, bảng
_SYMBOLS = re.compile(r"\s*[★☆✓✔✗✘❖◆◇■□▪▫●○◦•►▶◀➢➤➔✦✧✪✱❶❷❸❹❺❻❼❽❾❿]+\s*")
_PIPES = re.compile(r"\s*\|\s*")
_ARROWS = re.compile(r"\s*(?:→|⇒|=>|⟶|➝|➜|->)\s*")
_BI_ARROWS = re.compile(r"\s*(?:↔|⇔|<=>|<->)\s*")
_SPACED_DASH = re.compile(r"\s+[–—]\s+")
_SLASH_WORDS = re.compile(r"(?<=[A-Za-zÀ-ỹĐđ])\s*/\s*(?=[A-Za-zÀ-ỹĐđ])")
_HYPHEN_NUM_WORD = re.compile(r"(?<=\d)-(?=[A-Za-zÀ-ỹĐđ])")
_PLUS = re.compile(r"\s\+\s")


def _sentence_case(s: str) -> str:
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 10:
        return s
    if sum(c.isupper() for c in letters) / len(letters) < 0.8:
        return s
    low = s.lower()
    return low[:1].upper() + low[1:]


def normalize_for_speech(text: str, lang: str = "vi") -> str:
    s = text
    if _CUSTOM_RE is not None:
        s = _CUSTOM_RE.sub(lambda m: _CUSTOM_ABBR.get(m.group(0), m.group(0)), s)
    s = _SYMBOLS.sub(", ", s)
    s = _PIPES.sub("; ", s)
    if lang != "vi":
        s = _ARROWS.sub(", ", s)
        return re.sub(r"\s*,\s*,", ",", s).strip(" ,;")

    # 1) Cụm viết tắt ghép & bỏ chú thích viết tắt dư thừa trong ngoặc
    for pat, rep in _COMPOUND_PATTERNS:
        s = pat.sub(rep, s)

    # 2) Ngày tháng & quý/năm (trước khi xử lý số hiệu văn bản và dấu /)
    s = _DATE.sub(lambda m: f"ngày {int(m.group(2))} tháng {int(m.group(3))} năm {m.group(4)}", s)
    s = _MONTH_YEAR.sub(lambda m: f"{m.group(1)} {int(m.group(2))} năm {m.group(3)}", s)
    s = _QUARTER_YEAR.sub(
        lambda m: f"{m.group(1)} {roman_to_int(m.group(2)) or m.group(2)} năm {m.group(3)}", s
    )

    # 3) Số hiệu văn bản: 79-NQ/TW, 22/2021/NĐ-CP, 68/2025/QH15, Đ.15, K.2
    s = _DOC_SIGN.sub(_doc_sign, s)
    s = _DOCNO_QH.sub(lambda m: f"số {m.group(1)} năm {m.group(2)} của Quốc hội khóa {m.group(3)}", s)
    s = _QH_KHOA.sub(lambda m: f"Quốc hội khóa {m.group(1)}", s)
    s = _DIEU.sub(lambda m: f"Điều {m.group(1)}", s)
    s = _KHOAN.sub(lambda m: f"khoản {m.group(1)}", s)

    # 4) Số La Mã (kể cả chuỗi liệt kê "Đại hội IX, XI, XII, XIII")
    s = _ROMAN_LIST.sub(_expand_roman_list, s)
    lead = _LEAD_ROMAN.match(s)
    if lead and roman_to_int(lead.group(1)):
        s = f"{roman_to_int(lead.group(1))}. " + s[lead.end():]

    # 5) Khoảng số, ký hiệu toán học, phần trăm, đơn vị
    s = _APPROX_DUP.sub("", s)
    s = _APPROX.sub("khoảng ", s)
    s = _LE.sub("không quá ", s)
    s = _GE.sub("ít nhất ", s)
    s = _GT.sub("trên ", s)
    s = _LT.sub("dưới ", s)
    s = _PM.sub("cộng trừ ", s)
    s = _PCT_RANGE.sub(r"\1 đến \2 phần trăm", s)
    s = _YEAR_RANGE.sub(r"\1 đến \2", s)
    s = _NUM_ENDASH.sub(r"\1 đến \2", s)
    s = _PCT_PER.sub(r"\1 phần trăm một \2", s)
    s = _PCT.sub(r"\1 phần trăm", s)
    s = _PERMILLE.sub(r"\1 phần nghìn", s)
    s = _UNIT_PER_TIME.sub(
        lambda m: f"{m.group(1)} {'một' if m.group(2).lower() in ('năm', 'tháng', 'quý', 'tuần', 'ngày') else 'trên'} {m.group(2)}",
        s,
    )
    for pat, rep in _TECH_UNITS:
        s = pat.sub(rep, s)

    # 6) Viết tắt ngắn theo ngữ cảnh (XH, KT, NN, NS) & từ điển chữ viết tắt
    for pat, rep in _CTX_SHORT:
        s = pat.sub(rep, s)
    s = _ABBR_RE.sub(lambda m: ABBR[m.group(0)], s)

    # 7) Số hiệu ngắn còn lại kiểu 57/2024 -> 57 năm 2024
    s = _DOCNO.sub(lambda m: f"{m.group(1)} năm {m.group(2)}", s)

    # 8) Ký hiệu nối câu & dấu câu
    s = _BI_ARROWS.sub(" gắn với ", s)
    s = _ARROWS.sub(" dẫn đến ", s)
    s = s.replace("&", " và ")
    s = _PLUS.sub(" cộng ", s)
    s = _SPACED_DASH.sub(", ", s)
    s = _HYPHEN_NUM_WORD.sub(" ", s)
    s = _SLASH_WORDS.sub(", ", s)
    s = _sentence_case(s)
    s = re.sub(r"\bcủa\s+([^,;.()]{2,35}?)\s+của\s+\1\b", r"của \1", s, flags=re.I)
    s = re.sub(r"\s+([,.;:!?)\]])", r"\1", s)
    s = re.sub(r"\s*([,;])\s*(?:[,;]\s*)+", r"\1 ", s)
    s = re.sub(r"\(\s*[,;]\s*", "(", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" ,;")


def prepare(text: str, voice: str) -> str:
    lang = "vi" if (voice.startswith(("vi-", "vn:", "dev:")) and "en-" not in voice) else "en"
    return normalize_for_speech(text, lang)
