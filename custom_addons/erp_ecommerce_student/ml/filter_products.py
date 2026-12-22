"""Lọc ~2000 sản phẩm từ bộ TIKI (nhiều file .csv, mỗi file một ngành hàng).
Chạy: python filter_products.py THU_MUC_CSV products.csv"""
import pathlib, sys
import pandas as pd

def main(src, out, total=2000, seed=13):
    frames = []
    for f in sorted(pathlib.Path(src).rglob("*.csv")):
        df = pd.read_csv(f)
        missing = {"id", "name", "description", "price"} - set(df.columns)
        if missing:
            print("Bỏ qua", f.name, "thiếu cột", missing); continue
        df["category"] = f.stem
        frames.append(df)
    if not frames:
        sys.exit("Không có file CSV hợp lệ")
    df = pd.concat(frames, ignore_index=True)
    df["description"] = (df["description"].fillna("").astype(str)
                         .str.replace(r"<[^>]+>", " ", regex=True).str.replace(r"\s+", " ", regex=True).str.strip().str[:1000])
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df = df.dropna(subset=["id", "name", "price"])
    df = df[(df["price"] > 0) & (df["description"].str.len() >= 30)]
    df = df.drop_duplicates("id").drop_duplicates("name")
    df = df.sample(frac=1, random_state=seed)
    # lấy đều giữa các ngành, ngành nào thiếu thì ngành khác bù
    df["turn"] = df.groupby("category").cumcount()
    df = df.sort_values(["turn", "category"]).head(total)
    cols = [c for c in ("id", "name", "description", "price", "brand", "category") if c in df.columns]
    df[cols].to_csv(out, index=False)
    print(len(df), "sản phẩm ->", out)
    print(df["category"].value_counts().to_string())

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
