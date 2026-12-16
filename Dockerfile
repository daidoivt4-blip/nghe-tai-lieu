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

# Cài VieNeu-TTS gọn nhẹ (không kéo PyTorch / Gradio) và tải sẵn 6 tệp mô hình v3 Nano (~269 MB, 11 giọng Việt truyền cảm) vào thư mục cố định
ARG WITH_VIENEU=1
RUN if [ "$WITH_VIENEU" = "1" ]; then \
      pip install --no-cache-dir --user onnxruntime numpy PyYAML sea-g2p lameenc && \
      pip install --no-cache-dir --user --no-deps vieneu && \
      python -c "from huggingface_hub import hf_hub_download; d='/home/user/app/models/v3nano'; [hf_hub_download('pnnbao-ump/VieNeu-TTS-v3-Nano', f, local_dir=d) for f in ['text_encoder.onnx','duration_predictor.onnx','vector_estimator.onnx','codec_decoder.onnx','config.json','constants.npz']]; from vieneu import Vieneu; m=Vieneu(mode='v3nano', onnx_dir=d, threads=1); w=m.infer('Xin chào.', voice='Mỹ Duyên', steps=8); print('VieNeu v3 Nano OK, samples=', len(w))" && \
      rm -rf /home/user/.cache/huggingface; \
    fi

COPY --chown=user app ./app
COPY --chown=user static ./static

EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --proxy-headers --forwarded-allow-ips='*'"]
