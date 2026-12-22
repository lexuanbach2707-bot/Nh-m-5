# CUSTOMIZATION — `erp_ecommerce_student` (Odoo 19.0)

> Đồng bộ theo nhánh `feat/ecm-mf-02-03-05-cart-checkout-refund` (commit `a0e7853`). Chỉ liệt kê các mã yêu cầu, model, route và kiểm thử đã xác minh trong repo.

## 1. Thành phần có sẵn (Native) và dependencies
- **Dependencies (`__manifest__.py`):** `base`, `sales_team`, `sale`, `sale_stock`, `stock`, `account`, `payment`, `portal`, `website_sale`, `website_sale_stock`.
- **Phạm vi kế thừa gốc:** catalog sản phẩm (`product.template`, `is_published`), giỏ hàng/đơn bán (`sale.order`, `sale.order.line`), cổng khách hàng (`portal` / `/my/orders`), cấu hình website (`website`) và đối tác (`res.partner`).

## 2. Truy vết tính năng custom (`erp_ecommerce_student`)
| Mã yêu cầu | Phạm vi | Triển khai chính |
| :--- | :--- | :--- |
| `ECM-FR-01` / `ECM-MF-01` / `ECM-AC-01` | Công bố & chặn đặt sản phẩm ẩn qua URL | Kiểm tra `sale_ok`, `is_published`, giá `> 0` (chặn `NaN`/`Inf`, kiểm tra `company_id`) tại ORM và `/shop/cart/update` (`WebsiteSaleStudent`). |
| `ECM-FR-04` / `ECM-MF-04` / `ECM-AC-04` | Theo dõi giao nhận & bảo vệ chủ đơn | Trường `ecm_fulfillment_status`, `ecm_tracking_code` trên `sale.order` (tách khỏi `state`); chặn truy cập trái phép tại `/my/orders/<order_id>` (`CustomerPortalStudent`) và `GET /shop/ecm/order/<order_id>`. |
| `ECM-FR-02/03/05` / `ECM-MF-02,03,05` | Checkout/snapshot giá, payment idempotency, trả/hoàn | `erp.ecommerce.cart.snapshot`, `erp.ecommerce.return.request`, `sale_order_ext.py`, các route `POST /shop/ecm/add-guard`, `POST /shop/ecm/order-guard`, `POST /shop/ecm/payment-callback` (xác minh chữ ký webhook). |
| Kiểm thử bổ sung (`test_ecm_rqcore.py`, `test_ecm_pr3_gaps.py`) | Cô lập multi-company, idempotency, chống bypass | Chặn rò rỉ `idempotency_key` chéo công ty/chủ sở hữu, chặn bypass URL/redirect cho AI endpoint nội bộ, kiểm tra thu hồi quyền giữa job, cô lập ACL/record rule và kill-switch `ecm_feature_enabled`. |

## 3. Model và View mở rộng
- **Model mới (5):**
  - `erp.ecommerce.cart.snapshot` (`models/cart_snapshot.py`): snapshot bất biến giá/tồn giỏ hàng theo `business_key`, `source_version`, `expected_version`.
  - `erp.ecommerce.return.request` (`models/return_request.py`): yêu cầu trả hàng/hoàn tiền với `eligible_qty`, `eligible_refund_amount`, `refund_idempotency_key`, `refund_reference`.
  - `erp.ecommerce.ai.run` (`models/ai_run_proposal.py`): hàng đợi chạy AI nội bộ (retry, `cutoff_at`, `input_snapshot`, `model_version`, `model_checksum`, `_ecm_verify_runtime_preconditions`).
  - `erp.ecommerce.ai.proposal` (`models/ai_run_proposal.py`): đề xuất AI (`accept` / `reject` / `expire` có lưu `decision_reason`).
  - `ecommerce.ai.review` (`models/ecommerce_ai_review.py`): bản ghi rà soát AI legacy (`flag` / `approve` / `reset_pending`).
- **Model kế thừa (4):**
  - `sale.order` (`models/sale_order.py`, `models/sale_order_ext.py`): bổ sung trường ghi chú/điểm AI, `ecm_tracking_code`, `ecm_fulfillment_status`, `ecm_snapshot_version`, `ecm_price_snapshot`, `ecm_payment_status`, `ecm_payment_idempotency_key`, các quan hệ `One2many` và hàm guard/queue (`ecm_verify_server_prices`, `ecm_create_cart_snapshot`, `ecm_verify_webhook_signature`, `ecm_register_payment_idempotency`, `ecm_queue_ai_runs`, `action_queue_ecm_ai_runs`, `action_run_ecm_ai_review`). *(Lưu ý kỹ thuật: `ecm_snapshot_version` và `ecm_fulfillment_status` đang được khai báo ở cả hai file; `sale_order_ext.py` ghi đè `readonly=True` cho `ecm_snapshot_version`.)*
  - `sale.order.line`: cờ `is_ai_suggested`.
  - `website` (`models/website_ext.py`): `ecm_ai_model_endpoint`, `ecm_ai_risk_threshold` (mặc định `0.7`), `ecm_feature_enabled` (mặc định `True`), `ecm_payment_webhook_secret`, `_ecm_validate_internal_endpoint()`.
  - `res.partner` (`models/partner_ext.py`): `ecm_ai_consent`, `ecm_ai_consent_updated_at`.
- **Views (`views/sale_order_views.xml`, `views/student_views.xml`):**
  - Giữ tương thích ngược với commit gốc `89e168a` qua `view_order_form_inherit_ecommerce_student` (sau `payment_term_id`: `student_note`, `ai_recommendation_score`, `ecm_fulfillment_status`, `ecm_tracking_code`) song song với tab `Ecommerce AI & Audit` (`view_order_form_inherit_ecm_ai`). Trường `ecm_fulfillment_status` hiện ở cả hai vị trí (bản trong tab Audit là `readonly="1"`).

## 4. Phân quyền, cấu hình và tác vụ nền
- **Nhóm quyền (`security/groups.xml`):**
  - `group_ecm_student_user` (*Ecommerce AI Reviewer*, kế thừa `base.group_user`).
  - `group_ecm_student_manager` (*Ecommerce AI Manager*, kế thừa `group_ecm_student_user`).
- **ACL (`security/ir.model.access.csv`) — áp dụng cho cả 5 model mới:**
  - `group_ecm_student_user`, `sales_team.group_sale_salesman`: Read/Write/Create (`1,1,1,0`).
  - `group_ecm_student_manager`, `sales_team.group_sale_manager`: Toàn quyền (`1,1,1,1`).
  - Public/Portal không có ACL trực tiếp; chỉ truy cập qua controller có kiểm tra quyền `_can_access_order` / `check_access('read')`.
- **Record rules (`security/rules.xml`):** cả 5 model có rule toàn cục cô lập công ty (`[('company_id', 'in', company_ids)]`), rule nhân viên theo chủ sở hữu/người tạo (`owner_id` hoặc `create_uid`; riêng `ecommerce.ai.review` theo `create_uid` hoặc `order_id.user_id`), và rule quản lý `[(1, '=', 1)]` (vẫn chịu ràng buộc rule công ty).
- **Tham số & Cron (`noupdate="1"`):**
  - `ir.config_parameter`: `erp_ecommerce_student.ai_enabled` mặc định `0` (`data/ir_config_data.xml`).
  - `ir.cron`: `ir_cron_ecm_process_ai_runs` chạy mỗi `5` phút (`model._cron_process_ai_runs()`, `active=True`, `user_id=base.user_root`).

## 5. Trạng thái thành phần AI (`ECM-AI-01` & `ECM-AI-02`)
- **Phạm vi tích hợp phía Odoo (đã có trong repo):** model hàng đợi/đề xuất, kiểm tra `ecm_ai_consent` (opt-out), allowlist endpoint nội bộ, chuẩn hóa payload (bao gồm quy đổi VND sang USD), và 2 bản ghi mẫu synthetic (`demo/student_demo.xml`, `noupdate="1"`).
- **Ngoài phạm vi repo / chưa xác nhận:**
  - **ECM-AI-01 (`ECM-MF-06`):** tìm sản phẩm theo ngữ nghĩa (Thành viên 3 & 4) — **chưa có** service nội bộ, dataset, checkpoint model hay báo cáo đánh giá trong repo `Nh-m-5`.
  - **ECM-AI-02 (`ECM-MF-07`):** gợi ý sản phẩm cá nhân hóa (Thành viên 3 & 4) — **chưa có** service nội bộ, dataset, checkpoint model hay báo cáo đánh giá trong repo `Nh-m-5`.
- *Lưu ý demo:* `demo/student_demo.xml` đặt `noupdate="1"` nên nâng cấp `-u` trên DB cũ đã có demo sẽ không tự ghi đè 2 bản ghi đã nạp; chỉ DB cài mới kèm demo data mới nhận mô tả đã đồng bộ.

## 6. Kiểm thử tự động (commit `a0e7853`)
Đã chạy trên DB tạm `odoo_pr3_test` (`-u erp_ecommerce_student --test-enable --stop-after-init --test-tags /erp_ecommerce_student`): **`0 failed, 0 error(s) of 26 tests`**, gồm:
- `test_ecm_mf01_mf04.py`: 3 test (`AC-01`, `AC-04`, `MF-04`).
- `test_ecm_rqcore.py`: 5 test (bảo toàn state/tổng tiền khi lỗi, idempotency, snapshot v1→v2 hết hạn, cô lập multi-company/nhóm, thu hồi quyền ghi).
- `test_ecommerce_http.py`: 3 test (route giỏ hàng/chặn SP ẩn, chống IDOR tracking, chữ ký webhook & idempotency).
- `test_ecommerce_student.py`: 10 test (luồng snapshot/confirm, lệch giá/tồn, trả/hoàn một phần, RPC tampering, allowlist/timeout/opt-out, kill-switch, legacy review, contract payload AI và quy đổi VND→USD).
- `test_ecm_pr3_gaps.py`: 5 test (không rò rỉ idempotency key chéo công ty/chủ, chống bypass URL/redirect, thu hồi quyền giữa job, cô lập export/attachment/AI model).