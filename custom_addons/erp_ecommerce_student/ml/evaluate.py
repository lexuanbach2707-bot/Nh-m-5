"""Theo chuẩn AI mục 4-5: chọn alpha/ngưỡng trên dev; test: nDCG@5, Recall@5, MRR, no-match P/R, CI 95%, 3 seed."""
import json, math, pathlib, sys
import numpy as np
from train import ROOT, load, doc, init, train
from retrieval import BM25, Searcher, features

SEEDS = (13, 14, 15)

def metrics(found, rel):
    if not rel:
        ok = float(not found); return {"ndcg": ok, "recall": ok, "mrr": ok}
    dcg = sum((2 ** rel.get(p, 0) - 1) / math.log2(i + 2) for i, p in enumerate(found[:5]))
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(sorted(rel.values(), reverse=True)[:5]))
    mrr = next((1 / (i + 1) for i, p in enumerate(found) if p in rel), 0.0)
    return {"ndcg": dcg / idcg, "recall": len(set(found[:5]) & set(rel)) / len(rel), "mrr": mrr}

def run(searcher, products, queries, split):
    rows = []
    for qid, q in queries.items():
        if q["split"] == split:
            found = [products[h["index"]]["id"] for h in searcher.search(q["text"])]
            rows.append({"id": qid, "lang": q["lang"], "none": not q["rel"], "empty": not found,
                         **metrics(found, q["rel"])})
    return rows

def tune(make, alphas, products, queries):
    grid = [(a, t) for a in alphas for t in np.arange(0.02, 0.62, 0.02)]
    return max(grid, key=lambda g: np.mean([r["ndcg"] for r in run(make(*g), products, queries, "dev")]))

def mean(values):
    return round(float(np.mean(values)), 3) if len(values) else None

def ci(x):
    rng = np.random.default_rng(13)
    boot = [rng.choice(x, len(x)).mean() for _ in range(2000)]
    return [round(float(c), 3) for c in np.percentile(boot, [2.5, 97.5])]

def summary(rows):
    ans = [r for r in rows if not r["none"]]
    empty = [r for r in rows if r["empty"]]
    return {"n": len(rows), "ndcg@5": mean([r["ndcg"] for r in ans]), "recall@5": mean([r["recall"] for r in ans]),
            "mrr": mean([r["mrr"] for r in ans]), "ndcg_ci95": ci(np.array([r["ndcg"] for r in ans])),
            "ndcg_vi": mean([r["ndcg"] for r in ans if r["lang"] == "vi"]),
            "ndcg_en": mean([r["ndcg"] for r in ans if r["lang"] == "en"]),
            "no_match_precision": mean([float(r["none"]) for r in empty]),
            "no_match_recall": mean([float(r["empty"]) for r in rows if r["none"]])}

def main():
    data = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "ml/data"
    products, queries = load(data)
    docs = [doc(p) for p in products]
    hyb = lambda emb: (lambda a, t: Searcher(docs, emb, a, t))
    def char_only(a, t):
        s = Searcher(docs, None, a, t)
        s.bm25 = BM25(docs, tokenizer=features)
        return s
    mix = [0.2, 0.4, 0.5, 0.6, 0.8]
    def evaluate(make, alphas):
        a, t = tune(make, alphas, products, queries)
        dev = np.mean([r["ndcg"] for r in run(make(a, t), products, queries, "dev")])
        return float(dev), run(make(a, t), products, queries, "test")

    variants = {"baseline1_bm25": [(lambda a, t: Searcher(docs, None, a, t), [0])],
                "baseline2_char_ngram_bm25": [(char_only, [0])]}
    models = {s: train(products, queries, seed=s) for s in SEEDS}
    variants["model_hybrid"] = [(hyb(models[s]), mix) for s in SEEDS]
    variants["ablation1_no_hard_negative"] = [(hyb(train(products, queries, hard=False, seed=s)), mix) for s in SEEDS]
    variants["ablation2_no_lexical"] = [(hyb(models[s]), [1.0]) for s in SEEDS]
    variants["untrained_reference"] = [(hyb(init(64, s)), mix) for s in SEEDS]

    report, per_query, dev_score = {}, {}, {}
    for name, runs in variants.items():
        results = [evaluate(*r) for r in runs]
        sums = [summary(rows) for _, rows in results]
        report[name] = sums[0]
        if len(sums) > 1:
            report[name]["ndcg@5_seeds"] = [x["ndcg@5"] for x in sums]
        dev_score[name] = float(np.mean([d for d, _ in results]))
        per_query[name] = {r["id"]: np.mean([rows[i]["ndcg"] for _, rows in results])
                           for i, r in enumerate(results[0][1]) if not r["none"]}
        print(name, json.dumps(report[name]))
    best = max((n for n in variants if n.startswith("baseline")), key=dev_score.get)
    diff = np.array([per_query["model_hybrid"][q] - per_query[best][q] for q in per_query[best]])
    report["model_vs_strongest_baseline"] = {"baseline": best, "ndcg@5_diff": mean(diff), "ci95": ci(diff)}
    print(report["model_vs_strongest_baseline"])
    (ROOT / "data_model/eval_report.json").write_text(json.dumps(report, indent=2))
    meta = json.loads((ROOT / "data_model/meta.json").read_text())
    a, t = tune(hyb(np.load(ROOT / "data_model/search_ecm01.npz")["E"]), mix, products, queries)
    meta.update(alpha=float(a), threshold=round(float(t), 2))
    (ROOT / "data_model/meta.json").write_text(json.dumps(meta, indent=2))

if __name__ == "__main__":
    main()
