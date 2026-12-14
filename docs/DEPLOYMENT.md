# Deployment & Operations Guide

## 1. Vận hành Docker Compose
- Khởi động hệ thống: `docker compose up -d`
- Tắt hệ thống an toàn: `docker compose stop`
- Khởi động lại sau khi sửa code module: `docker compose restart web`

## 2. Sao lưu & Phục hồi (Backup & Restore)
1. Truy cập `http://localhost:8069/web/database/manager`.
2. **Backup:** Chọn database `odoo_lab` -> bấm **Backup** -> nhập Master Password -> chọn định dạng **ZIP** -> lưu vào thư mục `backups/`.
3. **Restore:** Bấm **Restore Database** -> nhập Master Password -> chọn file `.zip` -> đặt tên DB mới và xác nhận.

---

## Môi trường kiểm chứng & Giới hạn triển khai
- **Edition:** Odoo 19.0 Community Edition & PostgreSQL 15
- **Hệ điều hành:** Windows 11 + WSL 2 (Ubuntu) + Docker Desktop
- **Odoo Image Digest:** 
odoo:19.0
- **Postgres Image Digest:** 
postgres:15
- **Giới hạn:** Môi trường lab local (), , , chưa cấu hình Reverse Proxy/HTTPS và chưa tách role PostgreSQL cho production.
