# Software Requirements Specification (SRS)

## 1. Yêu cầu nghiệp vụ chuẩn (ERP)
- Quản lý đối tác: Khách hàng (`CUS001`), Nhà cung cấp (`SUP001`).
- Quản lý sản phẩm lưu kho: `P001` (Chuột USB), `P002` (Bàn phím USB), `KIT-01` (Bộ bàn phím và chuột).
- Vận hành liên thông quy trình Mua hàng (Purchase-to-Pay) và Bán hàng (Order-to-Cash) tự động cập nhật tồn kho và hóa đơn.

## 2. Yêu cầu Custom Addon
- **FR-01 (`lab_equipment`):** Quản lý danh mục thiết bị (`lab.equipment.category`) và hồ sơ thiết bị (`lab.equipment`).
- **FR-02 (Tính toán tự động):** Tự động tính `total_value = quantity * unit_price` theo đơn vị tiền tệ VND.
- **FR-03 (Quản lý trạng thái):** Chuyển đổi trạng thái thiết bị qua 3 mức: `Available` -> `In Use` -> `Maintenance`.
- **FR-04 (`lab_sale_extension`):** Thêm trường `Internal Project Code` (`lab_project_code`) trên form Báo giá/Đơn bán hàng.
- **NFR-01 (Phân quyền & Toàn vẹn):** Nhân viên nội bộ (`base.group_user`) được phép đọc/tạo/sửa nhưng không được xóa (`perm_unlink = 0`); mã thiết bị duy nhất, số lượng > 0.
