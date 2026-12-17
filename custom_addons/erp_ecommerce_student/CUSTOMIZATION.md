# CUSTOMIZATION — erp_ecommerce_student (Odoo 19.0)

## 1. Thành phần có sẵn (Native — `website_sale`)
- Catalog sản phẩm (`product.template`), công bố/ẩn (`is_published`).
- Giỏ hàng và đơn bán hàng (`sale.order`, `sale.order.line`).
- Cổng khách hàng xem đơn (`portal` / `/my/orders`).

## 2. Thành phần Custom (`erp_ecommerce_student`)
| Mã yêu cầu | Phạm vi | Triển khai |
| :--- | :--- | :--- |
| ECM-FR-01 / ECM-MF-01 / ECM-AC-01 | Công bố & chặn đặt sản phẩm ẩn qua URL | Kiểm tra `is_published` và `list_price > 0` tại ORM (`sale.order.line`) và route `/shop/cart/update`. |
| ECM-FR-04 / ECM-MF-04 / ECM-AC-04 | Theo dõi giao nhận & bảo vệ chủ đơn | Thêm field riêng `ecm_fulfillment_status`, `ecm_tracking_code` trên `sale.order` (không sửa `state` gốc); chặn truy cập trái phép tại `/my/orders/<order_id>`. |
| ECM-FR-02/03/05 (Thành viên 2) | Checkout, idempotency, trả/hoàn | Chưa gộp (PR riêng). |

## 3. Thành phần AI tự train (Thành viên 3 & 4)
- **ECM-AI-01 (`ECM-MF-06`):** Tìm sản phẩm theo ngữ nghĩa (chạy service nội bộ, không dùng API ngoài).
- **ECM-AI-02 (`ECM-MF-07`):** Gợi ý sản phẩm cá nhân hóa (chạy service nội bộ, tôn trọng opt-out).
