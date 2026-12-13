# Odoo 19.0 Community Lab — ABC Trading & Manufacturing

## 1. Tổng quan
Triển khai hệ thống Odoo 19.0 Community + PostgreSQL 15 bằng Docker Compose, cấu hình các phân hệ chuẩn (Sales, Purchase, Inventory, Invoicing, CRM, Contacts) và phát triển 2 custom addon:
- `lab_equipment`: Quản lý danh mục và hồ sơ thiết bị phòng lab.
- `lab_sale_extension`: Bổ sung trường mã dự án nội bộ (`lab_project_code`) vào đơn bán hàng (`sale.order`).

## 2. Hướng dẫn chạy dự án
1. Clone repository:
   `git clone https://github.com/lexuanbach2707-bot/b-i-odoo.git && cd b-i-odoo`
2. Tạo file cấu hình từ file mẫu:
   `cp .env.example .env && cp config/odoo.conf.example config/odoo.conf`
3. Khởi động container:
   `docker compose up -d`
4. Truy cập Odoo tại: `http://localhost:8069`

---

# Nh-m-5