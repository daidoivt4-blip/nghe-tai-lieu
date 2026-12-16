---
title: Nghe Tài Liệu
emoji: 🎧
colorFrom: indigo
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: Tải Word/PDF/EPUB lên và nghe AI đọc giọng tiếng Việt
---

# 🎧 Nghe Tài Liệu

Web cá nhân: tải lên **Word (.docx), PDF (cả bản scan), sách EPUB, TXT** → AI đọc cho bạn nghe bằng giọng tiếng Việt tự nhiên
(Microsoft Neural: *Hoài My* nữ, *Nam Minh* nam). Dùng tốt trên điện thoại, nghe được khi khoá màn hình.

## Tính năng
- Làm sạch văn bản PDF: nối dòng bị gãy, bỏ số trang, tiêu đề đầu/cuối trang lặp lại; tự nhận chương/mục lục.
- PDF dạng ảnh scan: tự nhận dạng chữ (OCR tiếng Việt).
- Tô sáng câu đang đọc, chạm vào câu bất kỳ để đọc từ đó, mục lục chương.
- Tốc độ 0.75× – 2×, hẹn giờ tắt (phút / hết chương), tự nhớ vị trí đang nghe của từng tài liệu.
- Điều khiển trên màn hình khoá & tai nghe Bluetooth (phát/dừng/câu trước/câu sau).
- Tải về MP3 (từng chương hoặc cả cuốn) để nghe khi không có mạng.
- Cài như ứng dụng (PWA) lên màn hình chính iPhone/Android.
- Bảo vệ bằng mật khẩu (biến bí mật `APP_PASSWORD`).

## Chạy trên máy tính
```
chay_tren_may.bat        (hoặc: pip install -r requirements.txt && uvicorn app.main:app --port 7860)
```

## Đưa lên Render.com (miễn phí)
[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/daidoivt4-blip/nghe-tai-lieu)

Cần nhập: `APP_PASSWORD` (mật khẩu vào web), `GH_STORE_TOKEN` (token GitHub để lưu thư viện vào kho riêng tư).

## Đưa lên Hugging Face Spaces
```
python deploy.py
```
