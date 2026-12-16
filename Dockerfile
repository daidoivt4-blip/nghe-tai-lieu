FROM python:3.12-slim

# Tesseract OCR (tiếng Việt + Anh) để đọc được PDF dạng ảnh scan
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-vie tesseract-ocr-eng ca-certificates libgomp1 antiword catdoc \
    && rm -rf /var/lib/apt/lists/*

# Hugging Face Spaces chạy bằng user id 1000
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

# Giọng Việt VieNeu-TTS (nhiều giọng miền Bắc) chạy ngay trên máy chủ — cần máy chủ >= 2 GB RAM.
# Bật bằng build-arg WITH_VIENEU=1 (Hugging Face Spaces). Mặc định tắt (Render gói miễn phí 512 MB).
ARG WITH_VIENEU=0
RUN if [ "$WITH_VIENEU" = "1" ]; then \
      (pip install --no-cache-dir --user vieneu lameenc soxr && \
       python -c "from vieneu import Vieneu; m=Vieneu(); m.infer('Xin chào.', voice='Thiện Minh'); print('VieNeu OK')") \
      || echo "Bỏ qua VieNeu"; \
    fi

COPY --chown=user app ./app
COPY --chown=user static ./static

EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --proxy-headers --forwarded-allow-ips='*'"]
