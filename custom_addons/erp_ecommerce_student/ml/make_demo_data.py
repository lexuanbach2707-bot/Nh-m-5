"""Sinh dữ liệu GIẢ để chạy thử pipeline. KHÔNG dùng làm số liệu báo cáo."""
import csv, pathlib
OUT = pathlib.Path(__file__).parent / "data"
# mã | tên | mô tả | giá | tồn | truy vấn train | truy vấn dev | truy vấn test
RAW = """
p01|Tai nghe bluetooth chống ồn|wireless noise cancelling headphones, không dây, pin 30 giờ|1290000|12|wireless headphones;tai nghe không dây|headphones chống ồn|noise cancelling headset
p02|Tai nghe có dây in-ear|wired earphones jack 3.5mm, giá rẻ|150000|40|wired earphones;tai nghe cắm dây|tai nghe giá rẻ có dây|cheap wired earbuds
p03|Chuột không dây văn phòng|wireless mouse, bấm êm silent click|220000|25|wireless mouse;chuột máy tính bấm êm|silent mouse|chuột không dây yên tĩnh
p04|Bàn phím cơ gaming|mechanical keyboard đèn LED RGB, chơi game|890000|7|mechanical keyboard;bàn phím chơi game|gaming keyboard RGB|bàn phím cơ có đèn
p05|Bình giữ nhiệt inox|thermos water bottle, giữ nóng lạnh 12 giờ|250000|30|thermos bottle;bình nước giữ nóng|insulated water bottle|bình đựng nước giữ lạnh
p06|Ba lô laptop chống nước|waterproof laptop backpack 15.6 inch|450000|15|laptop backpack;balo đựng máy tính|waterproof bag for laptop|cặp đeo lưng chống thấm
p07|Đèn bàn học LED|desk lamp chống cận, chỉnh độ sáng, đọc sách|320000|20|desk lamp;đèn đọc sách|study light|đèn làm việc chỉnh sáng
p08|Sạc dự phòng 20000mAh|power bank sạc nhanh cho điện thoại|520000|18|power bank;pin sạc dự phòng|portable phone charger|sạc điện thoại khi đi du lịch
p09|Giày chạy bộ nam|men running shoes, đế êm, thể thao|750000|9|running shoes;giày thể thao chạy|jogging sneakers|giày tập chạy đế êm
p10|Áo mưa bộ hai lớp|raincoat rain suit đi xe máy|180000|50|raincoat;quần áo đi mưa|rain jacket for motorbike|đồ che mưa đi xe
p11|Nồi chiên không dầu 5L|air fryer, nấu ăn ít dầu mỡ|1450000|6|air fryer;nồi nướng không cần dầu|oil free cooker|máy chiên ít dầu mỡ
p12|Máy xay sinh tố cầm tay|portable blender làm smoothie|390000|0|portable blender;máy xay trái cây|smoothie maker|máy làm sinh tố mini
"""
NONE = {"train": ["xe ô tô điện", "piano grand"], "dev": ["tủ lạnh side by side", "plane ticket"],
        "test": ["thức ăn cho mèo", "diamond ring"]}

def main():
    OUT.mkdir(exist_ok=True)
    rows = [line.split("|") for line in RAW.strip().splitlines()]
    with open(OUT / "products.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["id", "name", "description", "price", "qty"])
        w.writerows(r[:5] for r in rows)
    with open(OUT / "qrels.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["query_id", "split", "lang", "query", "product_id", "label"])
        n = 0
        def add(split, query, pid, label):
            lang = "vi" if not query.isascii() else "en"
            w.writerow(["q%03d" % n, split, lang, query, pid, label])
        for r in rows:
            for split, cell in zip(("train", "dev", "test"), r[5:]):
                for q in cell.split(";"):
                    n += 1; add(split, q, r[0], 2)
        for split, qs in NONE.items():
            for q in qs:
                n += 1; add(split, q, "", 0)

if __name__ == "__main__":
    main()
