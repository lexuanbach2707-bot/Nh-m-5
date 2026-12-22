# ECM-AI-01: experiment_protocol (BẢN NHÁP, chờ Leader duyệt ở G0)

- Câu hỏi: tìm đúng sản phẩm đang công bố theo truy vấn Việt/Anh và điều kiện mua.
- Target: relevance 0/1/2 do người chấm. Input: truy vấn, tên, mô tả, thuộc tính. Giá/tồn/quyền là filter cứng.
- Dữ liệu (CHƯA CÓ): >=500 truy vấn, >=2000 sản phẩm, >=5000 cặp, >=30% negative là hard negative.
  Nguồn/giấy phép: [điền]. Người chấm: [điền]. Test do 2 người chấm độc lập >=20%, báo cáo agreement.
- Split theo nhóm ý định, khoá trước khi train: 300/100/100 (60/20/20, khác mặc định 70/15/15 để test đủ 100). Hash: [điền].
- Model: bi-encoder n-gram băm (4096 x 64), InfoNCE, hard negative từ BM25, kết hợp BM25. Seed 13, 14, 15.
- Baseline: (1) BM25; (2) model nền đa ngữ chưa fine-tune [chưa làm; char n-gram BM25 hiện chỉ là tạm].
- Ablation: bỏ hard negative; bỏ BM25.
- Tuning trên dev: alpha {0.2,0.4,0.5,0.6,0.8}; ngưỡng 0.02 đến 0.60. Test chỉ mở khi đã khoá.
- Metric: nDCG@5 >=0.65; Recall@5 >=0.80; hơn baseline mạnh nhất >=0.05 nDCG@5; báo cáo MRR, no-match P/R, CI 95%.
- Phần cứng/ngân sách: [điền]. Người review: [điền].
