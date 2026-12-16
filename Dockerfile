FROM python:3.12-slim

# Tesseract OCR (tiếng Việt + Anh) + antiword/catdoc cho Word đời cũ (.doc)
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-vie tesseract-ocr-eng ca-certificates libgomp1 antiword catdoc \
    && rm -rf /var/lib/apt/lists/*

# Chạy bằng user id 1000 (tương thích cả Render và Hugging Face Spaces)
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Cài VieNeu-TTS gọn nhẹ + tối ưu INT8 tự kiểm định chất lượng âm thanh (>=90% tương quan với FP32) để chạy mượt trên CPU miễn phí
ARG WITH_VIENEU=1
RUN if [ "$WITH_VIENEU" = "1" ]; then \
      pip install --no-cache-dir --user onnxruntime onnx numpy PyYAML sea-g2p lameenc && \
      pip install --no-cache-dir --user --no-deps vieneu && \
      python -c "\
import shutil, numpy as np; \
from pathlib import Path; \
from huggingface_hub import hf_hub_download; \
from onnxruntime.quantization import quantize_dynamic, QuantType; \
from vieneu import Vieneu; \
fp = Path('/tmp/nano_fp32'); dst = Path('/home/user/app/models/v3nano'); \
fp.mkdir(parents=True, exist_ok=True); dst.mkdir(parents=True, exist_ok=True); \
files = ['text_encoder.onnx','duration_predictor.onnx','vector_estimator.onnx','codec_decoder.onnx','config.json','constants.npz']; \
[hf_hub_download('pnnbao-ump/VieNeu-TTS-v3-Nano', f, local_dir=str(fp)) for f in files]; \
[shutil.copy2(fp/f, dst/f) for f in ['config.json','constants.npz','duration_predictor.onnx','codec_decoder.onnx']]; \
[quantize_dynamic(str(fp/f), str(dst/f), weight_type=QuantType.QUInt8) for f in ['text_encoder.onnx','vector_estimator.onnx']]; \
txt = 'Xin chào các bạn, chúc một ngày học tập và làm việc thật hiệu quả.'; \
w1 = Vieneu(mode='v3nano', onnx_dir=str(fp), threads=2).infer(txt, voice='Mỹ Duyên', steps=7, sway=-1.0, seed=42); \
w2 = Vieneu(mode='v3nano', onnx_dir=str(dst), threads=2).infer(txt, voice='Mỹ Duyên', steps=7, sway=-1.0, seed=42); \
L = (min(len(w1), len(w2)) // 240) * 240; \
env = lambda w: np.sqrt(np.mean(w[:L].reshape(-1, 240)**2, axis=1)); \
corr = float(np.corrcoef(env(w1), env(w2))[0, 1]); \
print(f'INT8 vs FP32 audio correlation = {corr:.4f}'); \
(corr < 0.90) and ([shutil.copy2(fp/f, dst/f) for f in ['text_encoder.onnx','vector_estimator.onnx']], print('Reverted to FP32')) \
" && \
      pip uninstall -y onnx protobuf >/dev/null 2>&1 || true && \
      rm -rf /tmp/nano_fp32 /home/user/.cache/huggingface; \
    fi

COPY --chown=user app ./app
COPY --chown=user static ./static

EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --proxy-headers --forwarded-allow-ips='*'"]
