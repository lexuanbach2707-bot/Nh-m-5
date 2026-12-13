# Role & Permission Matrix

| Đối tượng / Vai trò | Model / Phân hệ | Read | Write | Create | Unlink (Xóa) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `base.group_user` | `lab.equipment.category` | 1 | 1 | 1 | 0 |
| `base.group_user` | `lab.equipment` | 1 | 1 | 1 | 0 |
| **Administrator** | Toàn hệ thống (`Settings`, `Apps`) | 1 | 1 | 1 | 1 |
| **Sales User** | `CRM`, `Sales`, `Contacts` | 1 | 1 | 1 | 0 |
| **Purchase User** | `Purchase`, `Contacts` | 1 | 1 | 1 | 0 |
| **Inventory User** | `Inventory` | 1 | 1 | 1 | 0 |
