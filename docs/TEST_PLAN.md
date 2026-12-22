# Test Plan & UAT Results

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
| :--- | :--- | :--- | :---: |
| **TC-01** | Mua 10 `P001` từ `SUP001`, xác nhận Receipt & Bill | Tồn kho `P001` = `10.00 Units` | Pass |
| **TC-02** | Bán 3 `P001` cho `CUS001`, xác nhận Delivery & Invoice | Tồn kho `P001` = `7.00 Units` | Pass |
| **TC-03** | Tạo thiết bị `EQ-001`, SL `3`, đơn giá `12.000.000 VND` | `total_value` tự tính = `36.000.000 đ` | Pass |
| **TC-04** | Nhập trùng mã `EQ-001` hoặc `quantity <= 0` | Hệ thống chặn lưu và báo lỗi SQL constraint | Pass |
| **TC-05** | Đăng nhập user thường (`base.group_user`) và xóa thiết bị | Hệ thống từ chối thao tác xóa (`perm_unlink = 0`) | Pass |
| **TC-06** | Nhập `PRJ-2026-001` trên báo giá và nhân bản đơn | Đơn gốc giữ mã; đơn nhân bản để trống mã | Pass |
---
## PR #3 Baseline (e4f51ce - Merged into main)
- **Hardening (`4958fae`):** `ContextVar` guards, `FOR UPDATE` DB locks, SSRF control-char validation, `return_request` `NaN`/`Inf`/`bool` guard, and pricelist-aware `_ecm_get_product_server_price()` (`qty`/`uom`).
- **Verification:** 38/38 tests pass across odoo_pr3_test and odoo_pr3_demo_test.
- **Demo Data:** student_demo.xml (6/6) and demo_products.xml (2/2).
- **Pending (out of PR #3):** mandatory webhook secret (`ECM-FR-03`), live payment gateway, `stock.picking`/`account.move` return/credit-note flow, and full AI training/service pipeline.