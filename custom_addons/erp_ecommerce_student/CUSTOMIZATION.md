# CUSTOMIZATION — `erp_ecommerce_student` (Odoo 19.0)

> Đồng bộ theo nhánh `feat/ecm-mf-02-03-05-cart-checkout-refund` (sau các commit `a0e7853`, `59ee3ae` và đợt hardening PR #3). Chỉ liệt kê mã yêu cầu, thành phần đã xác minh trong repo và tách bạch rõ phần `Pending` / chờ G0.

## 1. Thành phần có sẵn (Native) và dependencies
- **Dependencies (`__manifest__.py`):** `base`, `sales_team`, `sale`, `sale_stock`, `stock`, `account`, `payment`, `portal`, `website_sale`, `website_sale_stock`.
- **Phạm vi kế thừa gốc:** catalog sản phẩm (`product.template`, `is_published`), giỏ hàng/đơn bán (`sale.order`, `sale.order.line`), cổng khách hàng (`portal` / `/my/orders`), cấu hình website (`website`) và đối tác (`res.partner`).

## 2. Truy vết `REQUIREMENTS.md` (`ECM-FR`, `ECM-MF`, `ECM-RQ-CORE`, `ECM-AC`)
| Mã yêu cầu | Trạng thái | Triển khai đã xác minh / Phần còn thiếu (`Pending`) |
| :--- | :---: | :--- |
| `ECM-FR-01` / `ECM-MF-01` / `ECM-RQ-CORE-01` / `ECM-AC-01` | Một phần | Đã kiểm tra `sale_ok`, `is_published`, giá dương (chặn `NaN`/`Inf`, kiểm tra `company_id`) tại ORM và `/shop/cart/update` (`WebsiteSaleStudent`). **Chưa xác nhận:** variant, locale, mốc cập nhật khả dụng và lọc search/cache loại SP nháp hoặc thu hồi. |
| `ECM-FR-02` / `ECM-MF-02` / `ECM-RQ-CORE-02` / `ECM-AC-02` | Một phần | Đã có `erp.ecommerce.cart.snapshot`, `POST /shop/ecm/add-guard`, bỏ qua giá client, `_ecm_get_product_server_price()` tính giá server theo `order.pricelist_id` (kèm `qty`/`uom`), khóa ghi đè bằng `ContextVar` và bắt xác nhận lại khi đổi version (`v1 -> v2` hết hạn). **Pending (chờ G0):** khuyến mại/coupon nâng cao, phí giao riêng, TTL hết hạn giỏ theo thời gian và kiểm thử UI checkout `website_sale`. |
| `ECM-FR-03` / `ECM-MF-03` / `ECM-RQ-CORE-03` / `ECM-AC-03` | Một phần | Đã có `POST /shop/ecm/order-guard`, `POST /shop/ecm/payment-callback` xác minh chữ ký webhook, `ecm_payment_idempotency_key` cô lập theo công ty/chủ và cô lập `website` theo `company_id` (lệch công ty trả `False`). **Pending (chờ G0):** cổng thanh toán thật, khóa bắt buộc webhook secret (hiện secret rỗng vẫn trả `True`), giữ/nhả tồn kho khi thanh toán lỗi, xử lý callback đến trước redirect, đối soát mất kết nối và lập `account.move`. |
| `ECM-FR-04` / `ECM-MF-04` / `ECM-RQ-CORE-04` / `ECM-AC-04` | Một phần | Đã tách `ecm_fulfillment_status` (tính từ `picking_ids.state`, `qty_delivered`) và `ecm_tracking_code` khỏi `state`, khóa không cho lùi trạng thái `delivered` bằng `ContextVar`; chặn IDOR tại `/my/orders/<order_id>` và `GET /shop/ecm/order/<order_id>`; có test giao một phần. **Pending:** đồng bộ thực từ webhook hãng vận chuyển ngoài và hiển thị chi tiết từng đợt giao từ `stock.picking` lên portal. |
| `ECM-FR-05` / `ECM-MF-05` / `ECM-RQ-CORE-05` / `ECM-AC-05` | Một phần | Đã có `erp.ecommerce.return.request` tách `return_state`/`refund_state`, chặn `NaN`/`Inf`/`bool` trước `create()`/`write()`, khóa chuyển trạng thái bằng `ContextVar`, tính `eligible_qty`/`eligible_refund_amount`, `refund_idempotency_key` (timeout giữ `pending`, không hoàn lặp) và đối soát `action_confirm_refund_reconciliation`. **Pending (chờ G0):** chính sách hạn trả hàng, tách quyền kho vận cho `action_mark_received()`, tạo phiếu nhập trả kho (`stock.picking`) và credit note kế toán (`account.move`). |
| `ECM-FR-06` / `ECM-MF-06` / `ECM-AI-01` / `ECM-AC-06` | Pending (TV3 & 4) | Phía Odoo chỉ mới có khung hàng đợi/đề xuất, allowlist endpoint, chặn redirect/NaN/TypeError và kiểm tra `ai_enabled`. **Chưa có trong repo:** service nội bộ, dataset (500 contexts, 2.000 candidates, 5.000 cặp, >=30% hard negatives), checkpoint tự train, 2 baseline + 2 ablation, metric/slices/CI, phân tích lỗi và 30 ca tích hợp. |
| `ECM-FR-07` / `ECM-MF-07` / `ECM-AI-02` / `ECM-AC-07` | Pending (TV3 & 4) | Phía Odoo đã chặn `ECM-AI-02` khi thiếu `ecm_ai_consent` (cả `ecm_queue_ai_runs` và `action_run_ecm_ai_review`), hết hạn proposal khi opt-out. **Chưa có trong repo:** service nội bộ, model recommender tự train cùng bộ bằng chứng giống trên. |
| Mục 8 (NFR) & Hợp đồng AI | Một phần / Pending | Đã có kiểm tra quyền server, thay toàn bộ cờ bypass RPC (`ecm_allow_*`, `ecm_skip_version_bump`) bằng `ContextVar`, khóa hàng mức DB (`FOR UPDATE` / `_ecm_lock_stock_products`), chặn ký tự điều khiển thô trong SSRF validator (`website_ext.py`), kill-switch `ecm_feature_enabled`, `ai_enabled=0`, cô lập multi-company, không ghi raw exception vào chatter. **Pending:** HTTPS/TLS, benchmark hiệu năng (90% <= 5s, 100 CCU), kiểm thử đồng thời 2 phiên thật mua tồn cuối, kiểm thử chống lộ địa chỉ/liên hệ qua tìm kiếm công khai hoặc log, và chốt lại hợp đồng payload AI (`sale_order_ext.py` hiện gửi dữ liệu đơn hàng kèm quy đổi VND -> USD, khác đầu vào query/tương tác ở Mục 13). |

## 3. Model và View mở rộng
- **Model mới (5):**
  - `erp.ecommerce.cart.snapshot` (`models/cart_snapshot.py`): snapshot bất biến giá/tồn theo `business_key`, `source_version`, `expected_version`.
  - `erp.ecommerce.return.request` (`models/return_request.py`): yêu cầu trả/hoàn với `eligible_qty`, `eligible_refund_amount`, `refund_idempotency_key`, `refund_reference`.
  - `erp.ecommerce.ai.run` (`models/ai_run_proposal.py`): hàng đợi chạy AI nội bộ (retry, `cutoff_at`, `input_snapshot`, `model_version`, `model_checksum`, `_ecm_verify_runtime_preconditions`).
  - `erp.ecommerce.ai.proposal` (`models/ai_run_proposal.py`): đề xuất AI (`accept` / `reject` / `expire` có lưu `decision_reason`).
  - `ecommerce.ai.review` (`models/ecommerce_ai_review.py`): bản ghi rà soát AI legacy (`flag` / `approve` / `reset_pending`).
- **Model kế thừa (4):**
  - `sale.order` (`models/sale_order.py`, `models/sale_order_ext.py`): bổ sung ghi chú/điểm AI, `ecm_tracking_code`, `ecm_fulfillment_status`, `ecm_snapshot_version`, `ecm_price_snapshot`, `ecm_payment_status`, `ecm_payment_idempotency_key`, các quan hệ `One2many` và hàm guard/queue (`ecm_verify_server_prices`, `ecm_create_cart_snapshot`, `ecm_verify_webhook_signature`, `ecm_register_payment_idempotency`, `ecm_queue_ai_runs`, `action_queue_ecm_ai_runs`, `action_run_ecm_ai_review`). *(Lưu ý kỹ thuật: `ecm_snapshot_version` và `ecm_fulfillment_status` đang khai báo ở cả hai file; `sale_order_ext.py` ghi đè `readonly=True` cho `ecm_snapshot_version`.)*
  - `sale.order.line`: cờ `is_ai_suggested`.
  - `website` (`models/website_ext.py`): `ecm_ai_model_endpoint`, `ecm_ai_risk_threshold` (mặc định `0.7`), `ecm_feature_enabled` (mặc định `True`), `ecm_payment_webhook_secret`, `_ecm_validate_internal_endpoint()`.
  - `res.partner` (`models/partner_ext.py`): `ecm_ai_consent`, `ecm_ai_consent_updated_at`.
- **Views (`views/sale_order_views.xml`, `views/student_views.xml`):**
  - Giữ tương thích ngược commit `89e168a` qua `view_order_form_inherit_ecommerce_student` (sau `payment_term_id`: `student_note`, `ai_recommendation_score`, `ecm_fulfillment_status`, `ecm_tracking_code`) song song tab `Ecommerce AI & Audit` (`view_order_form_inherit_ecm_ai`, bản `ecm_fulfillment_status` trong tab là `readonly="1"`).

## 4. Phân quyền, cấu hình và tác vụ nền
- **Nhóm quyền (`security/groups.xml`):** `group_ecm_student_user` (*Ecommerce AI Reviewer*, kế thừa `base.group_user`), `group_ecm_student_manager` (*Ecommerce AI Manager*, kế thừa `group_ecm_student_user`).
- **ACL (`security/ir.model.access.csv`) — 5 model mới:** `group_ecm_student_user` và `sales_team.group_sale_salesman` (`1,1,1,0`); `group_ecm_student_manager` và `sales_team.group_sale_manager` (`1,1,1,1`). Public/Portal không có ACL trực tiếp, chỉ đi qua controller có kiểm tra quyền.
- **Record rules (`security/rules.xml`):** cả 5 model có rule toàn cục cô lập công ty (`[('company_id', 'in', company_ids)]`), rule nhân viên theo chủ sở hữu/người tạo (`owner_id` hoặc `create_uid`; riêng `ecommerce.ai.review` theo `create_uid` hoặc `order_id.user_id`), và rule quản lý `[(1, '=', 1)]` (vẫn chịu ràng buộc công ty).
- **Tham số & Cron (`noupdate="1"`):** `erp_ecommerce_student.ai_enabled` mặc định `0` (`data/ir_config_data.xml`); `ir_cron_ecm_process_ai_runs` chạy mỗi `5` phút (`model._cron_process_ai_runs()`, `active=True`, `user_id=base.user_root`).
- **Demo (`demo/demo_products.xml`, `demo/student_demo.xml`, `noupdate="1"`):** 2 sản phẩm demo (`demo_products.xml`) và 6 bản ghi mẫu (`student_demo.xml`), đã xác minh nạp đủ `2/2` và `6/6` khi cài mới với `--with-demo` trên `odoo_pr3_demo_test`; nâng cấp `-u` trên DB cũ không tự ghi đè bản ghi `noupdate="1"`.

## 5. Kiểm thử tự động (38 test trên `odoo_pr3_test` và `odoo_pr3_demo_test`)
Chạy với cờ `-u erp_ecommerce_student --test-enable --stop-after-init --test-tags /erp_ecommerce_student` (đạt `38/38` pass, `EXIT: 0` trên cả DB sạch `odoo_pr3_test` lẫn DB cài mới `--with-demo` `odoo_pr3_demo_test`):
- `test_ecm_mf01_mf04.py` (3): `AC-01`, `AC-04`, `MF-04`.
- `test_ecm_rqcore.py` (5): bảo toàn state/tổng tiền khi lỗi, idempotency, snapshot `v1 -> v2` hết hạn, cô lập multi-company/nhóm, thu hồi quyền ghi.
- `test_ecommerce_http.py` (3): route giỏ hàng/chặn SP ẩn, chống IDOR tracking, chữ ký webhook & idempotency.
- `test_ecommerce_student.py` (10): luồng snapshot/confirm, lệch giá/tồn, trả/hoàn một phần, RPC tampering, allowlist/timeout/opt-out, kill-switch, legacy review, contract payload AI và quy đổi VND -> USD.
- `test_ecm_pr3_gaps.py` (5): không rò rỉ idempotency key chéo công ty/chủ, chống bypass URL/redirect, thu hồi quyền giữa job, cô lập export/attachment/AI model.
- `test_ecm_hardening_fixes.py` (5): kiểm chứng vá bảo mật controller, SSRF ký tự điều khiển thô, idempotency và quyền truy cập.
- `test_ecm_models_hardening.py` (7): khóa `ContextVar` (chặn truyền cờ `ecm_allow_*` / `ecm_skip_version_bump` qua RPC), chặn `NaN`/`Inf`/`bool` ở `return_request`, khóa `cart_snapshot`, và kiểm chứng `_ecm_get_product_server_price()` tôn trọng `pricelist_id` đồng thời chặn sửa giá client.

*Ghi chú: chưa kiểm thử giao diện web thật trên container chính và chưa có kiểm thử tích hợp end-to-end với cổng thanh toán/vận chuyển/AI service thật.*
