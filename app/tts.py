"""Tổng hợp giọng nói nhiều tầng:
1. Microsoft Edge Neural TTS (miễn phí)            — giọng Hoài My / Nam Minh
2. Azure Speech chính thức (tuỳ chọn, có khoá)    — CÙNG giọng, gói F0 miễn phí 500k ký tự/tháng
3. Google Translate TTS (dự phòng cuối)          — để không bao giờ bị im lặng
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import io
import logging
import os
import random
import threading
import time
from collections import OrderedDict
from xml.sax.saxutils import escape

import aiohttp
import edge_tts

from .speechnorm import prepare

log = logging.getLogger("tts")

VOICES = [
    {"id": "vi-VN-HoaiMyNeural", "name": "Hoài My (nữ, miền Bắc)", "lang": "vi", "group": "ms"},
    {"id": "vi-VN-NamMinhNeural", "name": "Nam Minh (nam, miền Bắc)", "lang": "vi", "group": "ms"},
    {"id": "en-US-AvaMultilingualNeural", "name": "Ava (nữ, tiếng Anh)", "lang": "en", "group": "en"},
    {"id": "en-US-AndrewMultilingualNeural", "name": "Andrew (nam, tiếng Anh)", "lang": "en", "group": "en"},
    {"id": "en-GB-SoniaNeural", "name": "Sonia (nữ, Anh-Anh)", "lang": "en", "group": "en"},
]

# Giọng VieNeu-TTS (mã nguồn mở, chạy ngay trên máy chủ, không phụ thuộc dịch vụ ngoài)
VIENEU_PRESETS = [
    ("Thiện Minh", "Nam · Bắc · kể chuyện"), ("Mai Anh", "Nữ · Bắc · tin tức"),
    ("Hải Đăng", "Nam · Bắc · tự nhiên"), ("Trúc Ly", "Nữ · Bắc · tự nhiên"),
    ("Ngọc Huyền", "Nữ · Bắc · tự nhiên"), ("Thiền Tâm Đức", "Nam · Bắc · kể chuyện"),
    ("Minh Đức", "Nam · Bắc · tin tức"), ("Ngọc Linh", "Nữ · Bắc · kể chuyện"),
    ("Quỳnh Anh", "Nữ · Bắc · đọc truyện"), ("Thanh Bình", "Nam · Bắc · kể chuyện"),
    ("Đoan Trang", "Nữ · Bắc · tự nhiên"), ("Phạm Tuyên", "Nam · Bắc · tự nhiên"),
    ("Xuân Vĩnh", "Nam · Bắc · tự nhiên"), ("Quốc Tuấn", "Nam · Bắc · tự nhiên"),
    ("Thùy Dung", "Nữ · Nam · tin tức"), ("Thái Sơn", "Nam · Nam · kể chuyện"),
    ("Quang Sơn", "Nam · Trung · tự nhiên"), ("Ngọc Trân", "Nữ · Trung · tự nhiên"),
]
VIENEU_ENABLED = os.environ.get("VIENEU", "1") != "0" and importlib.util.find_spec("vieneu") is not None
if VIENEU_ENABLED:
    VOICES = VOICES[:2] + [
        {"id": f"vn:{n}", "name": f"{n} ({d.split(' · ')[0].lower()}, miền {d.split(' · ')[1]})", "lang": "vi",
         "group": "vieneu", "desc": d}
        for n, d in VIENEU_PRESETS
    ] + VOICES[2:]
VOICE_IDS = {v["id"] for v in VOICES}
DEFAULT_VOICE = "vi-VN-HoaiMyNeural"

AZURE_KEY = os.environ.get("AZURE_SPEECH_KEY", "").strip()
AZURE_REGION = os.environ.get("AZURE_SPEECH_REGION", "southeastasia").strip()
MP3_FORMAT = "audio-24khz-48kbitrate-mono-mp3"  # giống định dạng của Edge -> ghép file MP3 liền mạch

# Giới hạn kết nối đồng thời: dịch vụ Microsoft từ chối khi gửi dồn dập nhiều yêu cầu cùng lúc
_sem = asyncio.Semaphore(2)


class _LRU:
    def __init__(self, max_bytes: int = 150 * 1024 * 1024):
        self.data: OrderedDict[str, tuple[bytes, list]] = OrderedDict()
        self.size = 0
        self.max = max_bytes

    def get(self, k: str) -> tuple[bytes, list] | None:
        v = self.data.get(k)
        if v is not None:
            self.data.move_to_end(k)
        return v

    def put(self, k: str, v: tuple[bytes, list]) -> None:
        if k in self.data:
            return
        self.data[k] = v
        self.size += len(v[0])
        while self.size > self.max and self.data:
            _, old = self.data.popitem(last=False)
            self.size -= len(old[0])


_cache = _LRU()
_stats = {"edge_ok": 0, "edge_fail": 0, "azure_ok": 0, "azure_fail": 0, "google": 0,
          "last_error": "", "last_error_at": 0.0}


class _Breaker:
    """Cầu dao: Edge lỗi liên tiếp nhiều lần -> tạm bỏ qua một lúc để người nghe không phải chờ."""

    def __init__(self, threshold: int = 3, cooldown: float = 600, probe_every: float = 60):
        self.threshold, self.cooldown, self.probe_every = threshold, cooldown, probe_every
        self.streak = 0
        self.open_until = 0.0
        self.last_probe = 0.0
        self.tripped = False  # đã từng bị chặn -> sau thời gian nghỉ chỉ thử 1 lần (nửa mở)

    def available(self) -> bool:
        return time.time() >= self.open_until

    def half_open(self) -> bool:
        return self.tripped and self.available()

    def probe(self) -> bool:
        """Đang tạm ngưng: cứ 30 giây cho thử 1 lần để biết dịch vụ đã trở lại chưa."""
        now = time.time()
        if now - self.last_probe >= self.probe_every:
            self.last_probe = now
            return True
        return False

    def ok(self) -> None:
        self.streak = 0
        self.open_until = 0.0
        self.tripped = False

    def fail(self) -> None:
        self.streak += 1
        if self.streak >= self.threshold or self.tripped:
            self.open_until = time.time() + self.cooldown
            self.streak = 0
            self.tripped = True
            log.warning("Edge TTS bị chặn -> tạm ngưng %ds, dùng giọng dự phòng", self.cooldown)


_edge_breaker = _Breaker()


def stats() -> dict:
    return dict(_stats, cache_items=len(_cache.data), cache_mb=round(_cache.size / 1048576, 1),
                azure_configured=bool(AZURE_KEY), edge_paused=not _edge_breaker.available())


class TTSError(Exception):
    pass


def _note_error(e: Exception) -> None:
    _stats["last_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    _stats["last_error_at"] = time.time()


async def _edge(text: str, voice: str, rate: str, pitch: str) -> tuple[bytes, list]:
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, connect_timeout=8,
                                receive_timeout=30, max_retries=0, boundary="WordBoundary")
    buf = io.BytesIO()
    marks = []
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            buf.write(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            marks.append((chunk["offset"], chunk["duration"], chunk.get("text", "")))
    data = buf.getvalue()
    if not data:
        raise TTSError("Không nhận được âm thanh")
    return data, _word_timeline(text, marks)


def _word_timeline(text: str, marks: list) -> list:
    """[[bắt đầu ms, kết thúc ms, vị trí đầu (0..1), vị trí cuối (0..1)], ...] theo văn bản được đọc."""
    out = []
    n = max(1, len(text))
    low = text.lower()
    cursor = 0
    for off, dur, word in marks:
        w = (word or "").strip().lower()
        idx = low.find(w, cursor) if w else -1
        if idx < 0 or idx - cursor > 60:
            idx = cursor
        end = idx + max(1, len(w))
        cursor = end
        out.append([round(off / 10000), round((off + dur) / 10000), round(idx / n, 4), round(min(end, n) / n, 4)])
    return out


_azure_session: aiohttp.ClientSession | None = None


async def _azure(text: str, voice: str, rate: str, pitch: str) -> tuple[bytes, list]:
    global _azure_session
    if _azure_session is None or _azure_session.closed:
        _azure_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))
    lang = "-".join(voice.split("-")[:2])
    ssml = (f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='{lang}'>"
            f"<voice name='{voice}'><prosody rate='{rate}' pitch='{pitch}'>{escape(text)}</prosody></voice></speak>")
    url = f"https://{AZURE_REGION}.tts.speech.microsoft.com/cognitiveservices/v1"
    headers = {"Ocp-Apim-Subscription-Key": AZURE_KEY, "Content-Type": "application/ssml+xml",
               "X-Microsoft-OutputFormat": MP3_FORMAT, "User-Agent": "nghe-tai-lieu"}
    async with _azure_session.post(url, data=ssml.encode("utf-8"), headers=headers) as r:
        if r.status != 200:
            raise TTSError(f"Azure {r.status}: {(await r.text())[:150]}")
        data = await r.read()
    if not data:
        raise TTSError("Azure không trả âm thanh")
    return data, []


_vieneu_model = None
_vieneu_lock = threading.Lock()
_vieneu_info: dict = {"loaded": False, "load_s": None, "last_rtf": None, "mode": None}


def _vieneu_get():
    """Nạp mô hình VieNeu một lần (lần đầu mất ~10-60 giây)."""
    global _vieneu_model
    if _vieneu_model is None:
        if _vieneu_info.get("broken"):
            raise TTSError("VieNeu không khả dụng trên máy chủ này")
        from vieneu import Vieneu

        t = time.time()
        mode = os.environ.get("VIENEU_MODE", "v3turbo")
        kw = {}
        if mode == "v3turbo":
            kw["precision"] = os.environ.get("VIENEU_PRECISION", "fp32")
        try:
            _vieneu_model = Vieneu(mode, **kw)
        except Exception:
            _vieneu_info["broken"] = True
            raise
        _vieneu_info.update(loaded=True, load_s=round(time.time() - t, 1), mode=mode)
        log.info("Đã nạp VieNeu (%s) trong %.1fs", mode, time.time() - t)
    return _vieneu_model


def _to_mp3(wav, sr: int) -> bytes:
    """float32 -> MP3 24 kHz mono 48 kbps (cùng định dạng với giọng Microsoft để ghép file liền mạch)."""
    import numpy as np

    wav = np.asarray(wav, dtype=np.float32).reshape(-1)
    if sr != 24000:
        import soxr

        wav = soxr.resample(wav, sr, 24000)
    pcm = (np.clip(wav, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    try:
        import lameenc

        enc = lameenc.Encoder()
        enc.set_bit_rate(48)
        enc.set_in_sample_rate(24000)
        enc.set_channels(1)
        enc.set_quality(2)
        return bytes(enc.encode(pcm)) + bytes(enc.flush())
    except ImportError:
        import soundfile as sf

        buf = io.BytesIO()
        sf.write(buf, wav, 24000, format="MP3")
        return buf.getvalue()


def _vieneu_sync(text: str, voice_name: str) -> bytes:
    with _vieneu_lock:  # mô hình dùng chung -> mỗi lần đọc 1 câu
        m = _vieneu_get()
        t = time.time()
        wav = m.infer(text, voice=voice_name)
        sr = getattr(m, "sample_rate", 48000)
        dur = max(0.1, len(wav) / sr)
        _vieneu_info["last_rtf"] = round((time.time() - t) / dur, 2)
    return _to_mp3(wav, sr)


def vieneu_status() -> dict:
    return dict(_vieneu_info, enabled=VIENEU_ENABLED)


def available_voices() -> list[dict]:
    if _vieneu_info.get("broken"):
        return [v for v in VOICES if v.get("group") != "vieneu"]
    return VOICES


def _gtts_sync(text: str, lang: str) -> bytes:
    from gtts import gTTS

    buf = io.BytesIO()
    gTTS(text=text, lang=lang).write_to_fp(buf)
    return buf.getvalue()


async def synthesize(text: str, voice: str = DEFAULT_VOICE, rate: str = "+0%", pitch: str = "+0Hz",
                     allow_fallback: bool = True, attempts: int = 3) -> tuple[bytes, str, list]:
    """Trả về (mp3_bytes, engine, word_timeline).

    allow_fallback=False: chỉ dùng giọng Microsoft (Edge hoặc Azure) để file MP3 xuất ra đồng nhất.
    """
    text = text.strip()
    if not text:
        raise TTSError("Văn bản rỗng")
    if voice not in VOICE_IDS:
        voice = DEFAULT_VOICE
    text = prepare(text, voice) or text
    key = hashlib.sha1(f"{voice}|{rate}|{pitch}|{text}".encode()).hexdigest()
    hit = _cache.get(key)
    if hit:
        return hit[0], "cache", hit[1]

    # 0) Giọng VieNeu chạy trên máy chủ
    if voice.startswith("vn:"):
        try:
            data = await asyncio.to_thread(_vieneu_sync, text, voice[3:])
            _cache.put(key, (data, []))
            _stats["vieneu_ok"] = _stats.get("vieneu_ok", 0) + 1
            return data, "vieneu", []
        except Exception as e:  # noqa: BLE001
            _stats["vieneu_fail"] = _stats.get("vieneu_fail", 0) + 1
            _note_error(e)
            log.exception("VieNeu lỗi")
            if not allow_fallback:
                raise TTSError(f"Giọng VieNeu lỗi: {e}") from e
            voice = DEFAULT_VOICE  # dùng tạm giọng Microsoft

    last_exc: Exception | None = None
    async with _sem:
        # 1) Edge (miễn phí)
        if _edge_breaker.available():
            # đã từng bị chặn: chỉ thử 1 lần để không làm người nghe phải chờ
            edge_tries = 1 if (_edge_breaker.half_open() and attempts <= 3) else attempts
        elif not allow_fallback:
            # xuất MP3 (attempts lớn): kiên nhẫn chờ Edge; nghe trực tiếp: chỉ thử nhanh 1 lần
            edge_tries = 0 if AZURE_KEY else (attempts if attempts > 3 else 1)
        else:
            edge_tries = 1 if _edge_breaker.probe() else 0
        for i in range(edge_tries):
            try:
                data, words = await _edge(text, voice, rate, pitch)
                _cache.put(key, (data, words))
                _stats["edge_ok"] += 1
                _edge_breaker.ok()
                return data, "edge", words
            except Exception as e:  # noqa: BLE001
                last_exc = e
                _stats["edge_fail"] += 1
                _edge_breaker.fail()
                _note_error(e)
                log.warning("edge-tts lỗi (lần %d): %s", i + 1, type(e).__name__)
                if i < edge_tries - 1:
                    await asyncio.sleep(min(8.0, 0.7 * (2 ** i)) + random.uniform(0, 0.5))

        # 2) Azure chính thức (cùng giọng)
        if AZURE_KEY:
            for i in range(2):
                try:
                    data, words = await _azure(text, voice, rate, pitch)
                    _cache.put(key, (data, words))
                    _stats["azure_ok"] += 1
                    return data, "azure", words
                except Exception as e:  # noqa: BLE001
                    last_exc = e
                    _stats["azure_fail"] += 1
                    _note_error(e)
                    log.warning("azure lỗi: %s", e)
                    await asyncio.sleep(1)

    # 3) Google (dự phòng cuối)
    if allow_fallback:
        lang = "vi" if voice.startswith("vi-") else "en"
        try:
            data = await asyncio.to_thread(_gtts_sync, text, lang)
            _stats["google"] += 1
            return data, "google", []
        except Exception as e:  # noqa: BLE001
            _note_error(e)
            log.warning("gTTS lỗi: %s", e)
    raise TTSError(f"Dịch vụ giọng đọc đang bận, vui lòng thử lại sau ít phút. ({type(last_exc).__name__ if last_exc else ''})")
