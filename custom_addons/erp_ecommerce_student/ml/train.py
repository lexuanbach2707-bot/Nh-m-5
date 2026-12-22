"""Train bi-encoder tương phản (InfoNCE) với hard negative lấy từ BM25."""
import argparse, csv, hashlib, json, pathlib, sys
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "search_core"))
from retrieval import VOCAB, BM25, encode, hashed

def load(data):
    with open(data / "products.csv", encoding="utf-8") as f:
        products = list(csv.DictReader(f))
    queries = {}
    with open(data / "qrels.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            q = queries.setdefault(r["query_id"], {"split": r["split"], "lang": r["lang"], "text": r["query"], "rel": {}})
            if r["product_id"] and int(r["label"]) > 0:
                q["rel"][r["product_id"]] = int(r["label"])
    return products, queries

def doc(p):
    return p["name"] + " " + p["description"]

def init(dim, seed):
    return np.random.default_rng(seed).normal(0, 0.1, (VOCAB, dim))

def train(products, queries, hard=True, dim=64, epochs=60, lr=0.01, tau=0.1, seed=13):
    rng = np.random.default_rng(seed)
    E = init(dim, seed)
    docs = [doc(p) for p in products]
    ids = [p["id"] for p in products]
    D = [hashed(d) for d in docs]
    bm25 = BM25(docs)
    pairs = []  # (câu, chỉ số dương, tập chỉ số không được coi là âm)
    for q in queries.values():
        if q["split"] == "train" and q["rel"]:
            pos = {ids.index(p) for p in q["rel"]}
            pairs += [(q["text"], i, pos) for i in pos]
    pairs += [(p["name"], i, {i}) for i, p in enumerate(products)]
    m, v, t = np.zeros_like(E), np.zeros_like(E), 0
    for _ in range(epochs):
        for j in rng.permutation(len(pairs)):
            text, pos, excluded = pairs[j]
            pool = [i for i in range(len(docs)) if i not in excluded]
            neg = []
            if hard:
                s = bm25.scores(text)
                neg = [i for i in sorted(pool, key=lambda i: -s[i]) if s[i] > 0][:3]
            rest = [i for i in pool if i not in neg]
            neg += list(rng.choice(rest, min(len(rest), 7 - len(neg)), replace=False))
            cand = [pos] + [int(i) for i in neg]
            qid = hashed(text)
            q, qn = encode(E, qid)
            enc = [encode(E, D[i]) for i in cand]
            V = np.array([e[0] for e in enc])
            logit = V @ q / tau
            p = np.exp(logit - logit.max()); p /= p.sum(); p[0] -= 1
            G = np.zeros_like(E)
            def back(idx, vec, norm, g):
                np.add.at(G, idx, (g - vec * (vec @ g)) / (norm * len(idx)))
            back(qid, q, qn, p @ V / tau)
            for k, i in enumerate(cand):
                back(D[i], enc[k][0], enc[k][1], p[k] * q / tau)
            t += 1
            m = 0.9 * m + 0.1 * G
            v = 0.999 * v + 0.001 * G * G
            E -= lr * (m / (1 - 0.9 ** t)) / (np.sqrt(v / (1 - 0.999 ** t)) + 1e-8)
    return E

if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--data", type=pathlib.Path, default=ROOT / "ml/data")
    args = a.parse_args()
    products, queries = load(args.data)
    out = ROOT / "data_model"
    for name, hard in (("search_ecm01", True), ("ablation_no_hard_neg", False)):
        np.savez_compressed(out / (name + ".npz"), E=train(products, queries, hard=hard).astype(np.float32))
        print("saved", name)
    digest = hashlib.sha256(b"".join((args.data / f).read_bytes() for f in ("products.csv", "qrels.csv"))).hexdigest()
    (out / "meta.json").write_text(json.dumps({"data_sha256": digest, "seed": 13, "dim": 64, "epochs": 60}, indent=2))
