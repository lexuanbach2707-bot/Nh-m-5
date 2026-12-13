# Software Design Document (SWD)

## 1. Kiến trúc hạ tầng
- **Container `web` (`odoo:19.0`):** Cổng `127.0.0.1:8069:8069`, mount `./addons` -> `/mnt/extra-addons` và `./config/odoo.conf` -> `/etc/odoo/odoo.conf`.
- **Container `db` (`postgres:15`):** Lưu trữ dữ liệu qua volume `db_data`, kiểm tra kết nối bằng `pg_isready`.

## 2. Thiết kế kỹ thuật Custom Addons
- **`lab_equipment` (`depends: ['base']`):**
  - Models: `lab.equipment.category` (`One2many`) và `lab.equipment` (`Many2one` với `ondelete='restrict'`).
  - Logic: `@api.depends('quantity', 'unit_price', 'currency_id')` tính `total_value` (`store=True`); ràng buộc SQL `UNIQUE(code)`, `CHECK(quantity > 0)`.
  - Giao diện: Chuẩn XML Odoo 19 (`<list>`, `<form>`, `<search>`).
- **`lab_sale_extension` (`depends: ['sale_management']`):**
  - Kế thừa model `sale.order` thêm trường `lab_project_code` (`copy=False`).
  - Kế thừa view `sale.view_order_form`, dùng `<xpath expr="//field[@name='partner_id']" position="after">` chèn trường mới.
