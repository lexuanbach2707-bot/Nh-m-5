# Odoo 19.0 Community 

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
---
## PR #3 Baseline (e4f51ce - Merged into main)
- **Hardening (`4958fae`):** `ContextVar` guards, `FOR UPDATE` DB locks, SSRF control-char validation, `return_request` `NaN`/`Inf`/`bool` guard, and pricelist-aware `_ecm_get_product_server_price()` (`qty`/`uom`).
- **Verification:** 38/38 tests pass across odoo_pr3_test and odoo_pr3_demo_test.
- **Demo Data:** student_demo.xml (6/6) and demo_products.xml (2/2).
- **Pending (out of PR #3):** mandatory webhook secret (`ECM-FR-03`), live payment gateway, `stock.picking`/`account.move` return/credit-note flow, and full AI training/service pipeline.