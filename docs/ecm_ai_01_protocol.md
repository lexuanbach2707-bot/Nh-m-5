# ECM-AI-01: Protocol (bản nháp chờ Bách duyệt)

## 1. Dữ liệu
- Nguồn: TIKI E-Commerce, Fashion Products Dataset
  https://www.kaggle.com/datasets/michaelminhpham/vietnamese-tiki-e-commerce-dataset
- License trên Kaggle: **Other (ghi trong mô tả)**; mô tả ghi dùng cho mục đích học tập. Dữ liệu do người đăng thu thập từ TIKI. Chỉ dùng cho đồ án, không đăng lại dữ liệu lên repo.
- Lấy khoảng 2.000 sản phẩm bằng `ml/filter_products.py` (seed 13), trải đều các ngành. Giới hạn: chủ yếu hàng thời trang.
- Truy vấn: khoảng 500, người viết, Việt và Anh. Chia 300 train / 100 dev / 100 test theo nhóm ý định (khác mặc định 70/15/15 để test đủ 100).
- Cặp chấm: 500 × 10 ứng viên = 5.000, gom từ BM25 và model nền.

## 2. Quy tắc chấm 0/1/2
| Điểm | Nghĩa | Ví dụ: “áo khoác nam chống nước” |
| --- | --- | --- |
| 2 | Đúng loại hàng và đúng mọi điều kiện | Áo khoác nam ghi chống nước |
| 1 | Đúng loại hàng, thiếu hoặc không rõ điều kiện phụ | Áo khoác nam không nói chống nước |
| 0 | Sai loại hàng hoặc sai điều kiện bắt buộc | Áo khoác nữ; ba lô |

- Chỉ dựa vào thông tin sản phẩm ghi ra. Không xem điểm của model. Không dùng AI chấm.
- Truy vấn không có sản phẩm 1 hoặc 2 là truy vấn “không có kết quả”.
- Bách và nhóm chấm độc lập 20% truy vấn test (`to_label_nguoi_2.csv`); báo cáo tỉ lệ đồng ý; bất đồng do người thứ ba quyết.

## 3. Train (đã chốt: Google Colab)
- Fine-tune `intfloat/multilingual-e5-small` bằng contrastive loss với hard negative, kết hợp BM25. Seed 13, 14, 15.
- Chỉ tải trọng số, chạy tại chỗ, không gọi API suy luận. Ghi lại phiên bản model và loại GPU.
- Colab là máy đám mây: chỉ đưa lên dữ liệu công khai của đồ án, không đưa dữ liệu khách hàng.
- Baseline: BM25; model nền chưa fine-tune. Ablation: bỏ hard negative; bỏ BM25.
- Ngưỡng và alpha chỉ chọn trên dev. Test mở sau khi chốt.

## 4. Ngưỡng đạt
nDCG@5 ≥ 0,65; Recall@5 ≥ 0,80; hơn baseline mạnh nhất ≥ 0,05 nDCG@5; báo cáo MRR, no-match precision/recall, CI 95%.

Người duyệt: ______  Ngày: ______
