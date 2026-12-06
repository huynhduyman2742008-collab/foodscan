---
title: FoodScan
emoji: 🥫
colorFrom: red
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
---

# FoodScan — Tra cứu Thông tin Bao bì Thực phẩm

**Nhóm 8386** — Khoa Công nghệ Thông tin, Trường Đại học Khoa học Tự nhiên – ĐHQG-HCM.

Ứng dụng quét ảnh bao bì và tra cứu nhanh thông tin thực phẩm, đồ uống tiếng Việt:

- **Surya OCR:** Tự động xoay ảnh theo EXIF, tối ưu kích thước ảnh và nhận diện chữ trên bao bì chính xác (đã tải sẵn trọng số trong Docker image).
- **Gemini AI (Lọc lĩnh vực & chuẩn hóa từ khóa):** Kiểm tra nội dung có thuộc nhóm thực phẩm/đồ uống hay không, đồng thời trích xuất và chuẩn hóa thương hiệu, tên sản phẩm có dấu, hương vị/dung tích và từ khóa tìm kiếm.
- **Tìm kiếm Web song song 2 nhánh:** Truy vấn đồng thời nguồn thông tin dinh dưỡng và trang sản phẩm, phân loại ưu tiên trang chính hãng, nguồn sức khỏe uy tín và siêu thị/cửa hàng.
- **Giao diện Dark/Light & PWA:** Thiết kế đáp ứng trên máy tính và điện thoại, hỗ trợ cài đặt trực tiếp như ứng dụng di động (Progressive Web App) và quét mã QR chia sẻ.

## Cấu hình triển khai (Hugging Face Spaces)

1. Vào **Settings → Variables and secrets** của Space.
2. Tạo secret mới tên `GEMINI_API_KEY` với khóa Gemini API của bạn.
3. Khởi động lại Space; kiểm tra trạng thái tại endpoint `/api/health` (`api_key_configured: true`, `ocr_ready: true`).
