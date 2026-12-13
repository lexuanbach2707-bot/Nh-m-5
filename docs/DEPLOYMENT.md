# Deployment & Operations Guide

## 1. Vận hành Docker Compose
- Khởi động hệ thống: `docker compose up -d`
- Tắt hệ thống an toàn: `docker compose stop`
- Khởi động lại sau khi sửa code module: `docker compose restart web`

## 2. Sao lưu & Phục hồi (Backup & Restore)
1. Truy cập `http://localhost:8069/web/database/manager`.
2. **Backup:** Chọn database `odoo_lab` -> bấm **Backup** -> nhập Master Password -> chọn định dạng **ZIP** -> lưu vào thư mục `backups/`.
3. **Restore:** Bấm **Restore Database** -> nhập Master Password -> chọn file `.zip` -> đặt tên DB mới và xác nhận.
