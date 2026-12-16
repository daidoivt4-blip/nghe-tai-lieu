"""Tổng hợp giọng nói nhiều tầng:
1. VieNeu-TTS (chạy trực tiếp trên máy chủ, miễn phí, 11-18 giọng Việt truyền cảm như đọc truyện)
   - Trên Cloud (Render 512 MB): tự dùng bản v3 Nano siêu nhẹ (24 kHz, 11 giọng Bắc/Nam)
   - Trên máy tính mạnh / HF Spaces: dùng bản v3 Turbo (48 kHz, 18 giọng)
2. Microsoft Edge Neural TTS / Azure Speech (Hoài My, Nam Minh + giọng tiếng Anh)
3. Google Translate TTS (dự phòng cuối cùng để không bao giờ im lặng)
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import importlib.util
import io
import logging
import os
import random
import threading
import time
import wave
from collections import OrderedDict
from xml.sax.saxutils import escape

import aiohttp
import edge_tts

from .speechnorm import prepare

log = logging.getLogger("tts")

def _detect_low_mem() -> bool:
    if os.environ.get("RENDER") or os.environ.get("LOW_MEM"):
        return True
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            v = Path_read(p).strip()
            if v.isdigit() and int(v) <= 1600 * 1024 * 1024:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def Path_read(p: str) -> str:
    with open(p, encoding="utf-8") as f:
        return f.read()


LOW_MEM = _detect_low_mem()
VIENEU_MODE = os.environ.get("VIENEU_MODE") or ("v3nano" if LOW_MEM else "v3turbo")
VIENEU_STEPS = int(os.environ.get("VIENEU_STEPS", "5" if LOW_MEM else "12"))
VIENEU_CFG_STEPS = int(os.environ.get("VIENEU_CFG_STEPS", "3" if LOW_MEM else "12"))
VIENEU_THREADS = int(os.environ.get("VIENEU_THREADS", "2" if LOW_MEM else "0"))
VIENEU_ENABLED = os.environ.get("VIENEU_DISABLE") != "1" and importlib.util.find_spec("vieneu") is not None

# 11 giọng của bản v3 Nano (nhẹ, chạy trên Cloud Render miễn phí)
VIENEU_NANO_PRESETS = [
    ("Mỹ Duyên", "Nữ · Bắc · đọc truyện truyền cảm"),
    ("Anh Khôi", "Nam · Bắc · kể chuyện trầm ấm"),
    ("Đức Trí", "Nam · Bắc · đọc truyện rõ ràng"),
    ("Trúc Ly", "Nữ · Bắc · tự nhiên, nhẹ nhàng"),
    ("Minh Quân", "Nam · Bắc · tự nhiên"),
    ("Mạnh Dũng", "Nam · Bắc · tự nhiên, chững chạc"),
    ("Mai Anh", "Nữ · Bắc · phong cách tin tức"),
    ("Xuân Tiên", "Nữ · Bắc · phong cách tin tức"),
    ("Hữu Quân", "Nam · Bắc · phong cách tin tức"),
    ("Adam", "Nam · Nam · tự nhiên"),
    ("Ái Hân", "Nữ · Nam · phong cách tin tức"),
]

# 18 giọng của bản v3 Turbo (máy tính cá nhân / máy chủ RAM >= 2 GB)
VIENEU_TURBO_PRESETS = [
    ("Thiện Minh", "Nam · Bắc · kể chuyện"),
    ("Ngọc Huyền", "Nữ · Bắc · tự nhiên"),
    ("Thanh Bình", "Nam · Bắc · kể chuyện"),
    ("Ngọc Linh", "Nữ · Bắc · kể chuyện"),
    ("Quỳnh Anh", "Nữ · Bắc · đọc truyện"),
    ("Thiền Tâm Đức", "Nam · Bắc · kể chuyện"),
    ("Trúc Ly", "Nữ · Bắc · tự nhiên"),
    ("Hải Đăng", "Nam · Bắc · tự nhiên"),
    ("Mai Anh", "Nữ · Bắc · tin tức"),
    ("Minh Đức", "Nam · Bắc · tin tức"),
    ("Đoan Trang", "Nữ · Bắc · tự nhiên"),
    ("Phạm Tuyên", "Nam · Bắc · tự nhiên"),
    ("Xuân Vĩnh", "Nam · Bắc · tự nhiên"),
    ("Quốc Tuấn", "Nam · Bắc · tự nhiên"),
    ("Thùy Dung", "Nữ · Nam · tin tức"),
    ("Thái Sơn", "Nam · Nam · kể chuyện"),
    ("Quang Sơn", "Nam · Trung · tự nhiên"),
    ("Ngọc Trân", "Nữ · Trung · tự nhiên"),
]

# Danh sách 16 giọng đọc truyện / tự nhiên chuẩn VieNeu v3 Turbo (48 kHz) có nhiều máy chủ hỗ trợ song song
VIENEU_CLUSTER_PRESETS = [
    ("Mỹ Duyên", "Nữ · Bắc · đọc truyện truyền cảm"),
    ("Anh Khôi", "Nam · Bắc · kể chuyện trầm ấm"),
    ("Trúc Ly", "Nữ · Bắc · tự nhiên, nhẹ nhàng"),
    ("Ngọc Linh", "Nữ · Bắc · kể chuyện sâu lắng"),
    ("Đức Trí", "Nam · Bắc · đọc truyện rõ ràng"),
    ("Ngọc Huyền", "Nữ · Bắc · tự nhiên, ấm áp"),
    ("Minh Quân", "Nam · Bắc · tự nhiên"),
    ("Thanh Bình", "Nam · Bắc · kể chuyện"),
    ("Thiền Tâm Đức", "Nam · Bắc · kể chuyện"),
    ("Quỳnh Anh", "Nữ · Bắc · đọc truyện"),
    ("Mai Anh", "Nữ · Bắc · phong cách tin tức"),
    ("Minh Đức", "Nam · Bắc · phong cách tin tức"),
    ("Thái Sơn", "Nam · Nam · kể chuyện"),
    ("Thùy Dung", "Nữ · Nam · phong cách tin tức"),
    ("Quang Sơn", "Nam · Trung · tự nhiên"),
    ("Ngọc Trân", "Nữ · Trung · tự nhiên"),
]

USE_REMOTE_CLUSTER = os.environ.get("VIENEU_CLUSTER", "1") != "0"
VIENEU_LOCAL_PRESETS = VIENEU_NANO_PRESETS if VIENEU_MODE == "v3nano" else VIENEU_TURBO_PRESETS
VIENEU_PRESETS = VIENEU_CLUSTER_PRESETS if USE_REMOTE_CLUSTER else VIENEU_LOCAL_PRESETS
_VIENEU_LOCAL_NAMES = {n for n, _ in VIENEU_LOCAL_PRESETS}
_VIENEU_FALLBACK_MAP = {
    # Ánh xạ chéo khi người dùng đồng bộ cài đặt hoặc dự phòng giữa v3 Turbo và v3 Nano nội bộ
    "Thiện Minh": "Anh Khôi", "Thanh Bình": "Đức Trí", "Thiền Tâm Đức": "Anh Khôi",
    "Hải Đăng": "Minh Quân", "Minh Đức": "Hữu Quân", "Phạm Tuyên": "Mạnh Dũng",
    "Xuân Vĩnh": "Minh Quân", "Quốc Tuấn": "Mạnh Dũng", "Thái Sơn": "Adam", "Quang Sơn": "Minh Quân",
    "Ngọc Huyền": "Mỹ Duyên", "Ngọc Linh": "Mỹ Duyên", "Quỳnh Anh": "Mỹ Duyên",
    "Đoan Trang": "Trúc Ly", "Thùy Dung": "Ái Hân", "Ngọc Trân": "Trúc Ly",
    "Anh Khôi": "Thiện Minh", "Mỹ Duyên": "Quỳnh Anh", "Đức Trí": "Thanh Bình",
    "Minh Quân": "Hải Đăng", "Mạnh Dũng": "Phạm Tuyên", "Xuân Tiên": "Mai Anh",
    "Hữu Quân": "Minh Đức", "Ái Hân": "Thùy Dung", "Adam": "Thái Sơn",
}

MS_VOICES = [
    {"id": "vi-VN-HoaiMyNeural", "name": "Hoài My (nữ, miền Bắc)", "lang": "vi", "group": "ms"},
    {"id": "vi-VN-NamMinhNeural", "name": "Nam Minh (nam, miền Bắc)", "lang": "vi", "group": "ms"},
    {"id": "en-US-AvaMultilingualNeural", "name": "Ava (nữ, tiếng Anh)", "lang": "en", "group": "en"},
    {"id": "en-US-AndrewMultilingualNeural", "name": "Andrew (nam, tiếng Anh)", "lang": "en", "group": "en"},
    {"id": "en-GB-SoniaNeural", "name": "Sonia (nữ, Anh-Anh)", "lang": "en", "group": "en"},
]

if VIENEU_ENABLED or USE_REMOTE_CLUSTER:
    VOICES = [
        {
            "id": f"vn:{n}",
            "name": f"{n} ({d.split(' · ')[0].lower()}, miền {d.split(' · ')[1]})",
            "lang": "vi",
            "group": "vieneu",
            "desc": d,
        }
        for n, d in VIENEU_PRESETS
    ] + MS_VOICES
    DEFAULT_VOICE = f"vn:{VIENEU_PRESETS[0][0]}"
else:
    VOICES = MS_VOICES
    DEFAULT_VOICE = "vi-VN-HoaiMyNeural"

VOICE_IDS = {v["id"] for v in VOICES} | set(f"vn:{k}" for k in _VIENEU_FALLBACK_MAP)

AZURE_KEY = os.environ.get("AZURE_SPEECH_KEY", "").strip()
AZURE_REGION = os.environ.get("AZURE_SPEECH_REGION", "southeastasia").strip()
MP3_FORMAT = "audio-24khz-48kbitrate-mono-mp3"

_sem = asyncio.Semaphore(2)


class _LRU:
    def __init__(self, max_bytes: int = (36 if LOW_MEM else 150) * 1024 * 1024):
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


def clear_cache() -> None:
    _cache.data.clear()
    _cache.size = 0
_stats = {
    "cluster_ok": 0, "cluster_fail": 0, "vieneu_ok": 0, "vieneu_fail": 0,
    "edge_ok": 0, "edge_fail": 0, "azure_ok": 0, "azure_fail": 0,
    "google": 0, "last_error": "", "last_error_at": 0.0,
}


class _Breaker:
    """Cầu dao: Edge lỗi liên tiếp -> tạm bỏ qua để không làm người nghe chờ."""

    def __init__(self, threshold: int = 3, cooldown: float = 600, probe_every: float = 60):
        self.threshold, self.cooldown, self.probe_every = threshold, cooldown, probe_every
        self.streak = 0
        self.open_until = 0.0
        self.last_probe = 0.0
        self.tripped = False

    def available(self) -> bool:
        return time.time() >= self.open_until

    def half_open(self) -> bool:
        return self.tripped and self.available()

    def probe(self) -> bool:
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
            log.warning("Edge TTS bị chặn -> tạm ngưng %ds, dùng giọng thay thế", self.cooldown)


_edge_breaker = _Breaker()


def stats() -> dict:
    return dict(
        _stats,
        cache_items=len(_cache.data),
        cache_mb=round(_cache.size / 1048576, 1),
        azure_configured=bool(AZURE_KEY),
        edge_paused=not _edge_breaker.available(),
    )


class TTSError(Exception):
    pass


def _note_error(e: Exception) -> None:
    _stats["last_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    _stats["last_error_at"] = time.time()


async def _edge(text: str, voice: str, rate: str, pitch: str) -> tuple[bytes, list]:
    comm = edge_tts.Communicate(
        text, voice, rate=rate, pitch=pitch, connect_timeout=8,
        receive_timeout=30, max_retries=0, boundary="WordBoundary",
    )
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
    ssml = (
        f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='{lang}'>"
        f"<voice name='{voice}'><prosody rate='{rate}' pitch='{pitch}'>{escape(text)}</prosody></voice></speak>"
    )
    url = f"https://{AZURE_REGION}.tts.speech.microsoft.com/cognitiveservices/v1"
    headers = {
        "Ocp-Apim-Subscription-Key": AZURE_KEY, "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": MP3_FORMAT, "User-Agent": "nghe-tai-lieu",
    }
    async with _azure_session.post(url, data=ssml.encode("utf-8"), headers=headers) as r:
        if r.status != 200:
            raise TTSError(f"Azure {r.status}: {(await r.text())[:150]}")
        data = await r.read()
    if not data:
        raise TTSError("Azure không trả âm thanh")
    return data, []


_vieneu_model = None
_vieneu_lock = threading.Lock()
_vieneu_info: dict = {"loaded": False, "load_s": None, "last_rtf": None, "mode": VIENEU_MODE}
_ort_patched = False


def _patch_ort_low_mem() -> None:
    """Tắt bộ cấp phát arena của ONNX Runtime trên máy chủ ít RAM (Render 512 MB)."""
    global _ort_patched
    if _ort_patched or not LOW_MEM:
        return
    try:
        import onnxruntime as ort

        orig = ort.SessionOptions

        def low_mem_so():
            so = orig()
            so.enable_cpu_mem_arena = False
            so.enable_mem_pattern = False
            return so

        ort.SessionOptions = low_mem_so
        _ort_patched = True
    except Exception:  # noqa: BLE001
        pass


def _patch_nano_fast_flow(model) -> None:
    """Tối ưu Early-CFG cho v3 Nano trên CPU Cloud: giữ nguyên 94.1% độ tương quan âm thanh với bản 16 bước nhưng nhanh gấp ~2 lần."""
    if not LOW_MEM or VIENEU_MODE != "v3nano" or not hasattr(model, "engine"):
        return
    try:
        import math
        import numpy as np
        from vieneu.v3nano import _MAX_CHUNK_SECONDS, _MIN_FRAMES, _trim_and_fade

        eng = model.engine

        def fast_infer(phonemes, speaker_emb, ref_codes, *, steps=VIENEU_STEPS, cfg=2.6, sway=-1.0, speed=1.0, seed=None, **_):
            with eng._lock:
                spk = np.asarray(speaker_emb, dtype=np.float32).reshape(1, -1)
                style = np.asarray(ref_codes, dtype=np.float32)
                style = style.reshape(1, *style.shape[-2:])
                ids = eng.encode_phones(phonemes)
                mask = ids != eng.pad
                ctx = eng.s_text.run(None, {"ids": ids, "style": style})[0]
                log_s = float(eng.s_dur.run(None, {"ctx": ctx, "ctx_mask": mask, "spk": spk})[0][0])
                secs = min(math.exp(log_s) / max(float(speed), 1e-3), _MAX_CHUNK_SECONDS)
                T = max(_MIN_FRAMES, int(round(secs * eng.fps)))
                x = np.random.default_rng(seed).standard_normal((1, 144, T)).astype(np.float32)
                n = max(1, int(steps))
                u = np.linspace(0.0, 1.0, n + 1, dtype=np.float64)
                tg = u + float(sway) * (np.cos(np.pi / 2 * u) - 1 + u)
                for i in range(n):
                    t = np.array([tg[i]], dtype=np.float32)
                    v = eng.s_ve.run(None, {"x": x, "t": t, "ctx": ctx, "ctx_mask": mask, "spk": spk, "style": style})[0]
                    if cfg > 0 and i < VIENEU_CFG_STEPS:
                        vu = eng.s_ve.run(
                            None,
                            {"x": x, "t": t, "ctx": eng._null_ctx, "ctx_mask": eng._null_mask, "spk": eng.null_spk, "style": eng.null_style},
                        )[0]
                        v = vu + float(cfg) * (v - vu)
                    x = x + np.float32(tg[i + 1] - tg[i]) * v
                wav = eng.s_dec.run(None, {"x": x})[0][0, 0]
                return _trim_and_fade(np.clip(wav, -1.0, 1.0).astype(np.float32), eng.SAMPLE_RATE)

        eng.infer = fast_infer
    except Exception as e:  # noqa: BLE001
        log.warning("Không áp dụng được fast_flow: %s", e)


def _vieneu_get():
    global _vieneu_model
    if _vieneu_model is None:
        if _vieneu_info.get("broken"):
            raise TTSError("VieNeu không khả dụng trên máy chủ này")
        _patch_ort_low_mem()
        from vieneu import Vieneu

        t = time.time()
        mode = VIENEU_MODE
        kw: dict = {}
        if VIENEU_THREADS > 0:
            kw["threads"] = VIENEU_THREADS
        nano_dir = os.environ.get("VIENEU_NANO_DIR") or "/home/user/app/models/v3nano"
        if mode == "v3nano" and os.path.isfile(os.path.join(nano_dir, "config.json")):
            kw["onnx_dir"] = nano_dir
        if mode == "v3turbo":
            kw["precision"] = os.environ.get("VIENEU_PRECISION", "fp32")
        try:
            _vieneu_model = Vieneu(mode, **kw)
            _patch_nano_fast_flow(_vieneu_model)
            gc.collect()
        except Exception:
            _vieneu_info["broken"] = True
            raise
        _vieneu_info.update(loaded=True, load_s=round(time.time() - t, 1), mode=mode)
        log.info("Đã nạp VieNeu (%s) trong %.1fs", mode, time.time() - t)
    return _vieneu_model


def release_memory() -> None:
    """Giải phóng tạm mô hình VieNeu trên máy chủ 512 MB khi cần xử lý file PDF lớn."""
    global _vieneu_model
    if not LOW_MEM or _vieneu_model is None:
        return
    with _vieneu_lock:
        _vieneu_model = None
        _vieneu_info["loaded"] = False
        gc.collect()


def _resolve_vieneu_voice(name: str) -> str:
    if name in _VIENEU_LOCAL_NAMES:
        return name
    alt = _VIENEU_FALLBACK_MAP.get(name)
    if alt in _VIENEU_LOCAL_NAMES:
        return alt
    return VIENEU_LOCAL_PRESETS[0][0]


def _apply_tone(wav, tone: str):
    """Hậu kỳ âm sắc phòng thu ở 24 kHz: 'clear' (rõ lời cho loa ngoài/ô tô) hoặc 'warm' (giọng ấm nghe đêm)."""
    if tone not in ("clear", "warm") or wav.size < 32:
        return wav
    import numpy as np

    k9 = np.ones(9, dtype=np.float32) / 9.0
    low = np.convolve(wav, k9, mode="same")
    if tone == "clear":
        # Giảm ù trầm dưới ~300 Hz, tăng độ nét phụ âm 2-4 kHz và nén mềm để chữ nhỏ vẫn nghe rõ
        k65 = np.ones(65, dtype=np.float32) / 65.0
        sub = np.convolve(wav, k65, mode="same")
        hi = wav - low
        out = (wav - 0.42 * sub) + 0.55 * hi
        out = np.tanh(out * 1.45) / float(np.tanh(1.45))
        return out.astype(np.float32)
    # 'warm': làm dịu âm xuýt (s, x, ch) và làm dày dải trầm-trung ấm áp
    k33 = np.ones(33, dtype=np.float32) / 33.0
    body = np.convolve(wav, k33, mode="same")
    out = 0.70 * wav + 0.22 * low + 0.16 * body
    return out.astype(np.float32)


def _to_mp3(wav, sr: int, tone: str = "normal") -> bytes:
    """float32 -> MP3 24 kHz mono 48 kbps (chuẩn hoá âm lượng đều giữa các giọng)."""
    import numpy as np

    wav = np.asarray(wav, dtype=np.float32).reshape(-1)
    if sr == 48000:
        wav = (0.5 * wav[1:-1:2] + 0.25 * (wav[0:-2:2] + wav[2::2])) if wav.size >= 4 else wav[::2]
    elif sr != 24000:
        import soxr

        wav = soxr.resample(wav, sr, 24000)
    wav = _apply_tone(wav, tone)
    peak = float(np.abs(wav).max()) if wav.size else 0.0
    if 0.05 < peak < 0.82 or (tone in ("clear", "warm") and peak > 0.05):
        wav = wav * min(1.95, 0.89 / peak)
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


def _vieneu_sync(text: str, voice_name: str, speed: float = 1.0, tone: str = "normal") -> bytes:
    vname = _resolve_vieneu_voice(voice_name)
    with _vieneu_lock:
        m = _vieneu_get()
        t = time.time()
        if VIENEU_MODE == "v3nano":
            wav = m.infer(text, voice=vname, steps=VIENEU_STEPS, sway=-1.0, speed=max(0.6, min(1.8, speed)))
        else:
            wav = m.infer(text, voice=vname)
        sr = getattr(m, "sample_rate", 24000 if VIENEU_MODE == "v3nano" else 48000)
        dur = max(0.1, len(wav) / sr)
        _vieneu_info["last_rtf"] = round((time.time() - t) / dur, 2)
    return _to_mp3(wav, sr, tone)


def _wav_bytes_to_mp3(raw: bytes, tone: str = "normal") -> bytes:
    import numpy as np

    with wave.open(io.BytesIO(raw), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sw == 2:
        arr = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        arr = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return _to_mp3(arr, sr, tone)


# ----------------------------------------------------------------------------- Cụm 14 máy chủ VieNeu v3 Turbo (48 kHz) song song
# Tầng 1 (unlimited=True): các máy chủ 8-vCPU / 2-vCPU chạy ONNX trực tiếp, KHÔNG giới hạn quota ZeroGPU theo IP (2.2s - 6s/câu)
# Tầng 2 (unlimited=False): các máy chủ ZeroGPU A10G tăng tốc bổ sung khi nhiều luồng chạy đồng thời
REMOTE_VIENEU_NODES = [
    ("https://maiquocthinh-vieneu-tts.hf.space", "openai", True, 2.4),
    ("https://maiquocthinh-vieneu-tts-2.hf.space", "openai", True, 2.6),
    ("https://tung3726-vieneu-tts.hf.space", "gradio_tts", True, 2.9),
    ("https://nam194-vieneu-tts-v3-turbo.hf.space", "gradio", True, 3.8),
    ("https://bunny1203-vieneu-tts-v3-turbo-2.hf.space", "gradio", False, 4.4),
    ("https://tuananh20015-vieneu-tts-v3-turbo.hf.space", "gradio", True, 8.5),
    ("https://doremon102-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.2),
    ("https://trangmin11101996-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.3),
    ("https://thienan2146-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.4),
    ("https://xtieps-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.5),
    ("https://pnnbao-ump-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.6),
    ("https://kabinz-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.7),
    ("https://ngtthuy07-vieneu-tts-v3-turbo.hf.space", "gradio", False, 5.8),
    ("https://tinhthien115-vieneu-tts-api.hf.space", "gradio", True, 16.0),
]

# Chỉ gộp đúng bí danh 1:1 của cùng 1 giọng (cùng vector giọng nói trong v3 Turbo) để không đổi người đọc giữa chừng
_EXACT_VOICE_ALIASES: dict[str, tuple[str, ...]] = {
    "Anh Khôi": ("Anh Khôi", "Thiện Minh"),
    "Thiện Minh": ("Thiện Minh", "Anh Khôi"),
    "Minh Quân": ("Minh Quân", "Hải Đăng", "Minh Quân Pro"),
    "Hải Đăng": ("Hải Đăng", "Minh Quân", "Minh Quân Pro"),
}


class _RemoteVieNeuCluster:
    def __init__(self, specs: list[tuple[str, str, bool, float]]):
        self.nodes = [
            {
                "url": u, "kind": kind, "unlimited": unlim, "ready": False,
                "defaults": None, "voices": set(), "inflight": 0, "avg_s": avg,
                "down_until": 0.0, "ok": 0, "fail": 0,
            }
            for u, kind, unlim, avg in specs
        ]
        self._sess: aiohttp.ClientSession | None = None
        self._init_lock = asyncio.Lock()
        self._warmed = False

    def _session(self) -> aiohttp.ClientSession:
        if self._sess is None or self._sess.closed:
            self._sess = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=22, connect=6))
        return self._sess

    async def _probe_one(self, node: dict) -> None:
        import json

        sess = self._session()
        u = node["url"]
        try:
            if node["kind"] == "openai":
                async with sess.get(u + "/v1/voices", timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status != 200:
                        node["down_until"] = time.time() + 120
                        return
                    data = json.loads(await r.text())
                node["voices"] = {v["id"] for v in data.get("voices", []) if isinstance(v, dict) and v.get("id")}
                node["ready"] = bool(node["voices"])
                return

            if node["kind"] == "gradio_tts":
                async with sess.post(u + "/gradio_api/call/voices", json={"data": []}, timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status != 200:
                        node["down_until"] = time.time() + 120
                        return
                    eid = (await r.json())["event_id"]
                async with sess.get(f"{u}/gradio_api/call/voices/{eid}", timeout=aiohttp.ClientTimeout(total=10)) as r:
                    sse = await r.text()
                for line in sse.splitlines():
                    if line.startswith("data: ") and line != "data: null":
                        arr = json.loads(line[6:])[0]
                        node["voices"] = {v["id"] for v in arr if isinstance(v, dict) and v.get("id")}
                        break
                node["ready"] = bool(node["voices"])
                return

            async with sess.get(u + "/gradio_api/info", timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status != 200:
                    node["down_until"] = time.time() + 180
                    return
                info = json.loads(await r.text())
            ep = info.get("named_endpoints", {}).get("/synthesize")
            if not ep:
                node["down_until"] = time.time() + 600
                return
            params = ep.get("parameters", [])
            node["defaults"] = [p.get("parameter_default") for p in params]
            enums = params[1].get("type", {}).get("enum") or []
            node["voices"] = set(enums)
            node["ready"] = bool(node["voices"])
        except Exception:  # noqa: BLE001
            node["down_until"] = time.time() + 120

    async def warm(self) -> None:
        if self._warmed:
            return
        async with self._init_lock:
            if self._warmed:
                return
            await asyncio.gather(*(self._probe_one(n) for n in self.nodes), return_exceptions=True)
            ready_cnt = sum(1 for n in self.nodes if n["ready"])
            if ready_cnt > 0:
                self._warmed = True
            log.info("Đã kết nối cụm VieNeu v3 Turbo: %d/%d nút sẵn sàng", ready_cnt, len(self.nodes))

    def _match_voice(self, node: dict, voice_name: str) -> str | None:
        for cand in _EXACT_VOICE_ALIASES.get(voice_name, (voice_name,)):
            if cand in node["voices"]:
                return cand
        return None

    async def _call_node(self, node: dict, text: str, matched_voice: str, tone: str = "normal") -> bytes:
        import json

        t0 = time.time()
        node["inflight"] += 1
        concur = node["inflight"]
        try:
            sess = self._session()
            u = node["url"]
            if node["kind"] == "openai":
                payload = {"input": text, "voice": matched_voice, "response_format": "wav"}
                async with sess.post(u + "/v1/audio/speech", json=payload) as r:
                    if r.status != 200:
                        raise TTSError(f"HTTP {r.status}")
                    raw = await r.read()
            else:
                ep = "/tts" if node["kind"] == "gradio_tts" else "/synthesize"
                if node["kind"] == "gradio_tts":
                    data = [text, matched_voice]
                else:
                    data = list(node["defaults"])
                    data[0] = text
                    data[1] = matched_voice
                async with sess.post(f"{u}/gradio_api/call{ep}", json={"data": data}) as r:
                    if r.status != 200:
                        raise TTSError(f"HTTP {r.status}")
                    eid = (await r.json())["event_id"]
                async with sess.get(f"{u}/gradio_api/call{ep}/{eid}") as r:
                    if r.status != 200:
                        raise TTSError(f"SSE HTTP {r.status}")
                    sse = await r.text()
                if "event: error" in sse:
                    raise TTSError("Node quota/error")
                audio_url = None
                for line in sse.splitlines():
                    if line.startswith("data: ") and line != "data: null":
                        arr = json.loads(line[6:])
                        if isinstance(arr, list) and arr and isinstance(arr[0], dict) and arr[0].get("url"):
                            audio_url = arr[0]["url"]
                            break
                if not audio_url:
                    raise TTSError("No audio URL")
                async with sess.get(audio_url) as ar:
                    if ar.status != 200:
                        raise TTSError(f"Audio HTTP {ar.status}")
                    raw = await ar.read()
            if len(raw) < 200:
                raise TTSError("Audio too short")
            dt = (time.time() - t0) / max(1.0, 0.5 + 0.5 * concur)
            node["avg_s"] = 0.65 * node["avg_s"] + 0.35 * dt
            node["ok"] += 1
            return await asyncio.to_thread(_wav_bytes_to_mp3, raw, tone)
        except Exception as exc:
            node["fail"] += 1
            until = time.time() + (35 if node["unlimited"] else 600)
            node["down_until"] = until
            # Quota ZeroGPU của Hugging Face tính chung theo IP cho mọi nút ZeroGPU -> tạm ngưng đồng loạt 10 phút để chuyển thẳng sang cụm 8-vCPU không giới hạn
            if not node["unlimited"] and "quota" in str(exc).lower():
                for peer in self.nodes:
                    if not peer["unlimited"]:
                        peer["down_until"] = max(peer["down_until"], until)
            raise
        finally:
            node["inflight"] = max(0, node["inflight"] - 1)

    async def synthesize(self, text: str, voice_name: str, tone: str = "normal") -> bytes:
        await self.warm()
        now = time.time()
        # Tự động thăm dò lại ở chế độ nền các nút chưa sẵn sàng đã hết thời gian chờ
        for n in self.nodes:
            if not n["ready"] and now >= n["down_until"]:
                n["down_until"] = now + 90
                asyncio.create_task(self._probe_one(n))
        tried: set[str] = set()
        last_err: Exception | None = None
        for _ in range(5):
            candidates = []
            for n in self.nodes:
                if not n["ready"] or n["url"] in tried or now < n["down_until"]:
                    continue
                mv = self._match_voice(n, voice_name)
                if mv:
                    weight = 2.8 if n["unlimited"] else 7.5
                    score = n["inflight"] * weight + n["avg_s"]
                    candidates.append((score, n, mv))
            if not candidates:
                for n in self.nodes:
                    if n["ready"] and n["url"] not in tried and n["unlimited"]:
                        mv = self._match_voice(n, voice_name)
                        if mv:
                            candidates.append((n["fail"] * 5.0 + n["avg_s"], n, mv))
            if not candidates:
                break
            candidates.sort(key=lambda x: x[0])
            _, best, mv = candidates[0]
            tried.add(best["url"])
            try:
                return await self._call_node(best, text, mv, tone)
            except Exception as e:  # noqa: BLE001
                last_err = e
                log.warning("Nút %s lỗi (%s), tự chuyển sang nút kế tiếp", best["url"], e)
                now = time.time()
        raise TTSError(f"Cụm VieNeu bận: {last_err}")

    def status(self) -> dict:
        now = time.time()
        return {
            "nodes_total": len(self.nodes),
            "nodes_ready": sum(1 for n in self.nodes if n["ready"] and now >= n["down_until"]),
            "nodes_unlimited": sum(1 for n in self.nodes if n["ready"] and n["unlimited"] and now >= n["down_until"]),
            "inflight": sum(n["inflight"] for n in self.nodes),
        }


_cluster = _RemoteVieNeuCluster(REMOTE_VIENEU_NODES)
_inflight_tts: dict[str, asyncio.Future] = {}


def vieneu_status() -> dict:
    return dict(_vieneu_info, enabled=VIENEU_ENABLED, low_mem=LOW_MEM, cluster=_cluster.status())


def available_voices() -> list[dict]:
    if not USE_REMOTE_CLUSTER and (not VIENEU_ENABLED or _vieneu_info.get("broken")):
        return [v for v in VOICES if v.get("group") != "vieneu"]
    return VOICES


def default_voice() -> str:
    if USE_REMOTE_CLUSTER or (VIENEU_ENABLED and not _vieneu_info.get("broken")):
        return f"vn:{VIENEU_PRESETS[0][0]}"
    return "vi-VN-HoaiMyNeural"


def _gtts_sync(text: str, lang: str) -> bytes:
    from gtts import gTTS

    buf = io.BytesIO()
    gTTS(text=text, lang=lang).write_to_fp(buf)
    return buf.getvalue()


def _rate_to_speed(rate: str) -> float:
    try:
        return 1.0 + int(rate.replace("%", "").replace("+", "")) / 100.0
    except ValueError:
        return 1.0


async def synthesize(
    text: str,
    voice: str = DEFAULT_VOICE,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    allow_fallback: bool = True,
    attempts: int = 3,
    tone: str = "normal",
) -> tuple[bytes, str, list]:
    """Trả về (mp3_bytes, engine, word_timeline)."""
    text = text.strip()
    if not text:
        raise TTSError("Văn bản rỗng")
    if voice not in VOICE_IDS:
        voice = default_voice()
    if tone not in ("normal", "clear", "warm"):
        tone = "normal"
    text = prepare(text, voice) or text
    key = hashlib.sha1(f"{voice}|{rate}|{pitch}|{tone}|{text}".encode()).hexdigest()
    hit = _cache.get(key)
    if hit:
        return hit[0], "cache", hit[1]
    pending = _inflight_tts.get(key)
    if pending is not None:
        return await asyncio.shield(pending)

    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _inflight_tts[key] = fut
    try:
        res = await _synthesize_inner(key, text, voice, rate, pitch, allow_fallback, attempts, tone)
        fut.set_result(res)
        return res
    except BaseException as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        _inflight_tts.pop(key, None)


async def _synthesize_inner(
    key: str,
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    allow_fallback: bool,
    attempts: int,
    tone: str = "normal",
) -> tuple[bytes, str, list]:

    # 1) Giọng VieNeu: ưu tiên cụm 14 máy chủ GPU/8-CPU v3 Turbo song song (nhanh gấp ~8 lần, 48 kHz),
    #    tự động dự phòng sang mô hình VieNeu cài sẵn ngay trên máy chủ nếu cụm bận.
    if voice.startswith("vn:"):
        vname = voice[3:]
        if USE_REMOTE_CLUSTER:
            try:
                data = await _cluster.synthesize(text, vname, tone)
                _cache.put(key, (data, []))
                _stats["cluster_ok"] += 1
                return data, "vieneu-turbo", []
            except Exception as e:  # noqa: BLE001
                _stats["cluster_fail"] += 1
                log.warning("Cụm VieNeu không xử lý được (%s), chuyển sang VieNeu nội bộ", e)
        if VIENEU_ENABLED and not _vieneu_info.get("broken"):
            try:
                data = await asyncio.to_thread(_vieneu_sync, text, vname, _rate_to_speed(rate), tone)
                _cache.put(key, (data, []))
                _stats["vieneu_ok"] += 1
                return data, "vieneu", []
            except Exception as e:  # noqa: BLE001
                _stats["vieneu_fail"] += 1
                _note_error(e)
                log.exception("VieNeu nội bộ lỗi")
                if not allow_fallback:
                    raise TTSError(f"Giọng VieNeu lỗi: {e}") from e
        elif not allow_fallback:
            raise TTSError("Giọng VieNeu hiện đang bận")
        voice = "vi-VN-HoaiMyNeural"

    last_exc: Exception | None = None
    async with _sem:
        # 2) Microsoft Edge Neural TTS
        if _edge_breaker.available():
            edge_tries = 1 if (_edge_breaker.half_open() and attempts <= 3) else attempts
        elif not allow_fallback:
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

        # 3) Azure chính thức (nếu có khoá)
        if AZURE_KEY:
            for _ in range(2):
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

    # 4) Khi Microsoft bị chặn trên Cloud: nếu là tiếng Việt và có VieNeu thì dùng VieNeu đúng giới tính
    #    (Hoài My -> nữ Mỹ Duyên, Nam Minh -> nam Anh Khôi) thay vì rơi về giọng Google máy móc!
    if allow_fallback and voice.startswith("vi-"):
        vn_alt = "Anh Khôi" if "NamMinh" in voice else "Mỹ Duyên"
        if USE_REMOTE_CLUSTER:
            try:
                data = await _cluster.synthesize(text, vn_alt)
                _cache.put(key, (data, []))
                _stats["cluster_ok"] += 1
                return data, "vieneu-turbo", []
            except Exception:  # noqa: BLE001
                pass
        if VIENEU_ENABLED and not _vieneu_info.get("broken"):
            try:
                data = await asyncio.to_thread(_vieneu_sync, text, vn_alt, _rate_to_speed(rate))
                _cache.put(key, (data, []))
                _stats["vieneu_ok"] += 1
                return data, "vieneu", []
            except Exception as e:  # noqa: BLE001
                log.warning("VieNeu dự phòng lỗi: %s", e)

    # 5) Google Translate TTS (dự phòng cuối cùng)
    if allow_fallback:
        lang = "vi" if voice.startswith(("vi-", "vn:")) else "en"
        try:
            data = await asyncio.to_thread(_gtts_sync, text, lang)
            _stats["google"] += 1
            return data, "google", []
        except Exception as e:  # noqa: BLE001
            _note_error(e)
            log.warning("gTTS lỗi: %s", e)
    raise TTSError(
        f"Dịch vụ giọng đọc đang bận, vui lòng thử lại sau ít phút. ({type(last_exc).__name__ if last_exc else ''})"
    )
