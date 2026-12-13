# Data Dictionary

## 1. Model `lab.equipment.category`
- `name` (`Char`, required, unique): Tên danh mục thiết bị.
- `active` (`Boolean`, default=True): Trạng thái lưu trữ.
- `equipment_ids` (`One2many`): Danh sách thiết bị thuộc danh mục.

## 2. Model `lab.equipment`
- `code` (`Char`, required, unique, copy=False): Mã thiết bị.
- `name` (`Char`, required): Tên thiết bị.
- `category_id` (`Many2one`, required): Danh mục thiết bị.
- `purchase_date` (`Date`): Ngày mua.
- `quantity` (`Integer`, required, > 0): Số lượng.
- `currency_id` (`Many2one`, readonly): Tiền tệ mặc định `VND`.
- `unit_price` (`Monetary`, >= 0): Đơn giá.
- `total_value` (`Monetary`, computed, stored): Tổng giá trị.
- `state` (`Selection`): `available`, `in_use`, `maintenance`.
- `note` (`Text`): Ghi chú.

## 3. Mở rộng Model `sale.order`
- `lab_project_code` (`Char`, copy=False, index=True): Mã dự án nội bộ.
