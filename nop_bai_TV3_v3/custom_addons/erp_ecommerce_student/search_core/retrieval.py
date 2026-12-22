"""ECM-AI-01: BM25 + bi-encoder tự train (NumPy), chạy hoàn toàn offline."""
import math, re, unicodedata, zlib
from collections import Counter
import numpy as np

VOCAB = 4096

def normalize(text):
    text = unicodedata.normalize("NFD", (text or "").lower().replace("đ", "d"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn")

def words(text):
    return re.findall(r"[a-z0-9]+", normalize(text))

def features(text):
    feats = []
    for w in words(text):
        feats.append("w=" + w)
        s = "<%s>" % w
        feats += [s[i:i + n] for n in (3, 4) for i in range(len(s) - n + 1)]
    return feats

def hashed(text):
    return np.array([zlib.crc32(f.encode()) % VOCAB for f in features(text)], dtype=np.int64)

def encode(E, ids):
    """Trả về (vector đã chuẩn hoá, độ dài trước chuẩn hoá)."""
    if not len(ids):
        return np.zeros(E.shape[1]), 1.0
    u = E[ids].mean(axis=0)
    norm = float(np.linalg.norm(u)) or 1.0
    return u / norm, norm

class BM25:
    def __init__(self, docs, tokenizer=words, k1=1.2, b=0.75):
        self.tok, self.k1, self.b = tokenizer, k1, b
        self.tf = [Counter(tokenizer(d)) for d in docs]
        self.length = [sum(t.values()) for t in self.tf]
        self.avg = (sum(self.length) / len(docs)) if docs else 1
        df = Counter(w for t in self.tf for w in t)
        self.idf = {w: math.log(1 + (len(docs) - n + 0.5) / (n + 0.5)) for w, n in df.items()}

    def scores(self, query):
        out = np.zeros(len(self.tf))
        for w in set(self.tok(query)):
            for i, tf in enumerate(self.tf):
                f = tf.get(w, 0)
                if f:
                    den = f + self.k1 * (1 - self.b + self.b * self.length[i] / (self.avg or 1))
                    out[i] += self.idf[w] * f * (self.k1 + 1) / den
        return out

class Searcher:
    """docs chỉ gồm sản phẩm người hỏi được phép thấy và đã qua filter."""
    def __init__(self, docs, E=None, alpha=0.5, threshold=0.2):
        self.E, self.alpha, self.threshold = E, alpha, threshold
        self.bm25 = BM25(docs)
        if E is not None:
            self.D = np.array([encode(E, hashed(d))[0] for d in docs]).reshape(len(docs), E.shape[1])

    def search(self, query, k=10):
        if not words(query) or not self.bm25.tf:
            return []
        lex = self.bm25.scores(query)
        lex = lex / (lex + 3.0)  # đưa về [0, 1)
        if self.E is None:
            score, dense = lex, np.zeros(len(lex))
        else:
            dense = self.D @ encode(self.E, hashed(query))[0]
            score = self.alpha * dense + (1 - self.alpha) * lex
        order = np.argsort(-score, kind="stable")
        return [
            {"index": int(i), "score": round(float(score[i]), 4),
             "reason": "khớp từ khoá và ngữ nghĩa" if lex[i] > 0 and dense[i] > 0
             else "khớp từ khoá" if lex[i] > 0 else "gần nghĩa (mô hình học)"}
            for i in order[:k] if score[i] > self.threshold
        ]
