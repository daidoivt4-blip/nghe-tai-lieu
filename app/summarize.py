"""Tóm tắt ý chính, rút khung dàn ý, con số chỉ tiêu & câu hỏi ôn tập cho tài liệu tiếng Việt.

Thiết kế chuyên biệt cho sách lý luận, giáo trình ôn thi, văn bản Luật / Nghị quyết:
- Bám sát 100% câu chữ và số liệu gốc (không bịa số liệu/điều khoản).
- Xếp hạng luận điểm bằng TF-IDF + từ khoá kết luận/trọng tâm tiếng Việt + khử trùng lặp MMR.
- Tạo sẵn kịch bản đọc tóm tắt (~1-2 phút) để người dùng bấm nghe AI đọc ngay.
"""
from __future__ import annotations

import math
import re
from collections import Counter

_STOPWORDS = {
    "và", "của", "các", "những", "trong", "được", "cho", "với", "trên", "theo", "tại", "khi",
    "như", "này", "đó", "một", "có", "là", "để", "từ", "về", "đến", "hay", "hoặc", "nhưng",
    "cũng", "đã", "đang", "sẽ", "phải", "cần", "việc", "người", "nước", "ta", "hơn", "nhất",
    "rất", "vào", "ra", "lên", "xuống", "qua", "lại", "còn", "mà", "thì", "bởi", "do", "vì",
}

_KEY_CUES = re.compile(
    r"\b(mục tiêu|quan điểm|nhiệm vụ|giải pháp|đột phá|trọng tâm|cốt lõi|chủ đạo|động lực|"
    r"nguyên tắc|đặc trưng|bản chất|vai trò|ý nghĩa|kết luận|quy định|yêu cầu|phương hướng|"
    r"chiến lược|chủ trương|quyết tâm|bảo đảm|hoàn thiện)\b",
    re.I,
)

_METRIC_RE = re.compile(
    r"(?:\d+(?:[.,]\d+)?\s*(?:%|phần trăm|tỷ|triệu|nghìn|USD|đồng|năm|lần|km|ha)\b"
    r"|[≥≤><~≈]\s*\d+"
    r"|\b(?:đến năm|giai đoạn|tầm nhìn)\s+20\d{2}\b"
    r"|\b\d{1,4}\s*(?:[-/]\s*(?:NQ|NĐ|QĐ|TT|CT|KL)|/\s*20\d{2}\s*/\s*(?:QH|NĐ|TT)))",
    re.I,
)

_SUBHEAD_RE = re.compile(
    r"^(?:(?:câu|chương|phần|mục|tiểu mục|bài|điều)\s+\S+|[IVX]{1,5}\s*[.:\-–—)]|\d{1,2}(?:\.\d{1,2})?\s*[.)\-–—]|[a-eđ]\s*[.)])\s*\S",
    re.I,
)

_TOKEN_RE = re.compile(r"[A-Za-zÀ-ỹĐđ0-9]{2,}")

_ORDINALS = ("Thứ nhất", "Thứ hai", "Thứ ba", "Thứ tư", "Thứ năm", "Thứ sáu", "Thứ bảy", "Thứ tám")


def _tokens(s: str) -> list[str]:
    return [w.lower() for w in _TOKEN_RE.findall(s) if w.lower() not in _STOPWORDS and not w.isdigit()]


def _sim(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


def summarize_segments(
    segments: list[str],
    headings: list[str] | None = None,
    title: str = "Tài liệu",
    max_points: int = 6,
) -> dict:
    """Trả về {title, points, outline, metrics, questions, spoken_text, est_read_min}."""
    clean_segs = [re.sub(r"\s+", " ", (s or "").strip()) for s in segments if s and len(s.strip()) > 6]
    total_chars = sum(len(s) for s in clean_segs)
    if not clean_segs:
        return {
            "title": title, "points": [], "outline": [], "metrics": [],
            "questions": [], "spoken_text": "", "est_read_min": 0,
        }

    # 1) Khung dàn ý từ tiêu đề con và các câu đánh mục (1., 2., a), Điều...)
    outline: list[str] = []
    seen_out: set[str] = set()
    for h in (headings or []):
        ht = re.sub(r"\s+", " ", h.strip())
        if 4 <= len(ht) <= 160 and ht.lower() != title.strip().lower() and ht.lower() not in seen_out:
            seen_out.add(ht.lower())
            outline.append(ht)
    if len(outline) < 8:
        for s in clean_segs:
            if len(s) <= 150 and _SUBHEAD_RE.match(s) and s.lower() not in seen_out:
                seen_out.add(s.lower())
                outline.append(s)
                if len(outline) >= 10:
                    break

    # 2) Tách ứng viên câu luận điểm (độ dài vừa phải, đủ ý)
    candidates: list[tuple[int, str, list[str], set[str]]] = []
    df: Counter = Counter()
    head_set = {h.lower() for h in (headings or [])}
    for idx, seg in enumerate(clean_segs):
        if seg.lower() in head_set:
            continue
        for sent in re.split(r"(?<=[.!?…])\s+", seg):
            st = sent.strip()
            if not (45 <= len(st) <= 340):
                continue
            toks = _tokens(st)
            if len(toks) < 6:
                continue
            tset = set(toks)
            for w in tset:
                df[w] += 1
            candidates.append((idx, st, toks, tset))

    # Nếu đoạn ngắn ít câu dài -> nới ngưỡng để luôn có tóm tắt
    if len(candidates) < 3:
        for idx, st in enumerate(clean_segs):
            if len(st) >= 20 and st.lower() not in head_set:
                toks = _tokens(st) or st.lower().split()
                tset = set(toks)
                for w in tset:
                    df[w] += 1
                candidates.append((idx, st[:340], toks, tset))

    n_docs = max(1, len(candidates))
    tf: Counter = Counter()
    for _, _, toks, _ in candidates:
        tf.update(toks)

    title_words = set(_tokens(title))
    scored: list[tuple[float, int, str, set[str]]] = []
    total_segs = max(1, len(clean_segs))
    for idx, st, toks, tset in candidates:
        # Điểm thông tin từ khoá (TF * IDF nhẹ)
        info = sum((1 + math.log1p(tf[w])) * math.log1p(n_docs / (1 + df[w])) for w in tset) / (len(tset) ** 0.72)
        cue_hits = len(_KEY_CUES.findall(st))
        title_overlap = len(tset & title_words)
        pos_bonus = 1.18 if idx < max(3, int(total_segs * 0.15)) else (1.08 if idx > int(total_segs * 0.85) else 1.0)
        score = info * pos_bonus + cue_hits * 1.65 + title_overlap * 0.75
        if _METRIC_RE.search(st):
            score += 0.9
        scored.append((score, idx, st, tset))

    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[tuple[int, str, set[str]]] = []
    for score, idx, st, tset in scored:
        if len(picked) >= max_points:
            break
        if any(_sim(tset, prev_set) > 0.56 for _, _, prev_set in picked):
            continue
        picked.append((idx, st, tset))

    picked.sort(key=lambda x: x[0])
    points = [st for _, st, _ in picked]

    # 3) Rút con số, chỉ tiêu & mốc thời gian quan trọng
    metrics: list[str] = []
    point_set = set(points)
    seen_m: list[set[str]] = []
    for s in clean_segs:
        for sent in re.split(r"(?<=[.!?;])\s+", s):
            st = sent.strip()
            if not (25 <= len(st) <= 280) or not _METRIC_RE.search(st):
                continue
            tset = set(_tokens(st))
            if any(_sim(tset, ms) > 0.65 for ms in seen_m):
                continue
            seen_m.append(tset)
            metrics.append(st)
            if len(metrics) >= 6:
                break
        if len(metrics) >= 6:
            break

    # 4) Gợi ý câu hỏi tự ôn tập / kiểm tra
    questions: list[str] = []
    for h in outline[:3]:
        clean_h = re.sub(r"^(?:câu|chương|phần|mục|điều)\s+\S+\s*[:.\-–—)]?\s*", "", h, flags=re.I).strip()
        if len(clean_h) >= 8:
            questions.append(f"Trình bày nội dung cốt lõi về: {clean_h}?")
    if metrics:
        questions.append("Các con số chỉ tiêu, tỷ lệ hoặc mốc thời gian quan trọng cần nhớ trong phần này là gì?")
    if len(questions) < 3 and points:
        questions.append(f"Luận điểm trọng tâm nhất của \"{title[:80]}\" và ý nghĩa thực tiễn là gì?")

    # 5) Kịch bản nghe AI đọc bản tóm tắt (~1-2 phút)
    spoken_parts = [f"Tóm tắt trọng tâm phần: {title}."]
    for i, pt in enumerate(points):
        prefix = _ORDINALS[i] if i < len(_ORDINALS) else f"Ý {i + 1}"
        end_pt = pt if pt.endswith((".", "!", "?")) else pt + "."
        spoken_parts.append(f"{prefix}: {end_pt}")
    extra_metrics = [m for m in metrics if m not in point_set][:3]
    if extra_metrics:
        spoken_parts.append("Các số liệu và mốc đáng chú ý gồm:")
        for m in extra_metrics:
            spoken_parts.append(m if m.endswith((".", "!", "?")) else m + ".")

    return {
        "title": title,
        "points": points,
        "outline": outline[:8],
        "metrics": metrics,
        "questions": questions[:4],
        "spoken_text": " ".join(spoken_parts),
        "est_read_min": max(1, round(total_chars / 900)),
    }
