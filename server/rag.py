# -*- coding: utf-8 -*-
"""最小 RAG：知识库文档 → 切分 → TF-IDF 向量 → FAISS 检索。

为什么先用 TF-IDF 而不是 BGE/OpenAI embedding：
    - 离线可跑，不依赖网络和模型下载
    - CTF 知识点关键词密集，稀疏检索的基线不差
    - 接口留好，之后把 _vectorize 换成 embedding 模型即可

索引存在 data/rag/ 下（已 gitignore），知识库改动后自动重建。
"""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
KB_DIR = ROOT / "knowledge"
INDEX_DIR = ROOT / "data" / "rag"
INDEX_PATH = INDEX_DIR / "index.faiss"
META_PATH = INDEX_DIR / "meta.json"

CHUNK_SIZE = 500
CHUNK_OVERLAP = 80
MIN_SCORE = 0.05

_WORD_RE = re.compile(r"[a-z0-9_]+")
_CJK_RE = re.compile(r"[一-鿿]+")
_HEADING_RE = re.compile(r"(?m)^(#{1,3} .+)$")

_INDEX = None
_META = None


def tokenize(text):
    """ASCII 词 + 中文二元组。中文不分词，用 bigram 兜住大部分匹配。"""
    text = text.lower()
    tokens = _WORD_RE.findall(text)
    for run in _CJK_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


def split_sections(text):
    """按 Markdown 标题切段，返回 [(heading, body)]"""
    parts = _HEADING_RE.split(text)
    sections = []
    if parts and parts[0].strip():
        sections.append(("", parts[0].strip()))
    for i in range(1, len(parts), 2):
        heading = parts[i].strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if body:
            sections.append((heading, body))
    return sections


def chunk_section(heading, body):
    """长段落滑窗切分，保证每块不超过 CHUNK_SIZE"""
    chunks = []
    start = 0
    while start < len(body):
        end = min(len(body), start + CHUNK_SIZE)
        piece = body[start:end].strip()
        if piece:
            chunks.append((heading, piece))
        if end == len(body):
            break
        start = end - CHUNK_OVERLAP
    return chunks


def load_chunks():
    chunks = []
    if not KB_DIR.exists():
        return chunks
    for path in sorted(KB_DIR.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        for heading, body in split_sections(text):
            for h, piece in chunk_section(heading, body):
                chunks.append({
                    "source": path.name,
                    "heading": h,
                    "text": piece,
                })
    return chunks


def fingerprint():
    if not KB_DIR.exists():
        return ""
    items = []
    for path in sorted(KB_DIR.glob("*.md")):
        stat = path.stat()
        items.append((path.name, stat.st_size, stat.st_mtime_ns))
    return hashlib.sha1(json.dumps(items).encode("utf-8")).hexdigest()


def build(force=False):
    """建索引；知识库没变且索引存在时跳过。返回是否重建。"""
    global _INDEX, _META
    fp = fingerprint()
    if not force and INDEX_PATH.exists() and META_PATH.exists():
        meta = json.loads(META_PATH.read_text(encoding="utf-8"))
        if meta.get("fingerprint") == fp:
            _META = meta
            import faiss
            _INDEX = faiss.read_index(str(INDEX_PATH))
            return False

    chunks = load_chunks()
    if not chunks:
        _INDEX = None
        _META = {"fingerprint": fp, "chunks": [], "vocab": {}, "idf": []}
        return False

    # 文件名和标题各加权一次：文件名通常就是主题词（如 06-lsb-...）
    tokenized = [
        tokenize(c["text"] + " " + c["heading"] + " " + c["source"] + " " + c["source"])
        for c in chunks
    ]
    df = Counter()
    for toks in tokenized:
        df.update(set(toks))
    vocab = {tok: i for i, tok in enumerate(sorted(df))}
    n = len(chunks)
    idf = np.array(
        [np.log((1 + n) / (1 + df[tok])) + 1.0 for tok in vocab],
        dtype=np.float32,
    )

    mat = np.zeros((n, len(vocab)), dtype=np.float32)
    for row, toks in enumerate(tokenized):
        counts = Counter(t for t in toks if t in vocab)
        total = sum(counts.values())
        if not total:
            continue
        for tok, cnt in counts.items():
            mat[row, vocab[tok]] = (cnt / total) * idf[vocab[tok]]
        norm = np.linalg.norm(mat[row])
        if norm:
            mat[row] /= norm

    import faiss
    index = faiss.IndexFlatIP(len(vocab))
    index.add(mat)
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    faiss.write_index(index, str(INDEX_PATH))

    meta = {
        "fingerprint": fp,
        "chunks": chunks,
        "vocab": vocab,
        "idf": idf.tolist(),
        "built_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
    }
    META_PATH.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    _INDEX, _META = index, meta
    return True


def _ensure():
    global _INDEX, _META
    if _INDEX is not None and _META is not None:
        if _META.get("fingerprint") == fingerprint():
            return True
    build()
    return _INDEX is not None


def vectorize_query(query, vocab, idf):
    vec = np.zeros(len(vocab), dtype=np.float32)
    counts = Counter(t for t in tokenize(query) if t in vocab)
    total = sum(counts.values())
    if not total:
        return vec
    for tok, cnt in counts.items():
        vec[vocab[tok]] = (cnt / total) * idf[vocab[tok]]
    norm = np.linalg.norm(vec)
    if norm:
        vec /= norm
    return vec


def search(query, k=3):
    """返回 [{source, heading, text, score}]，按相似度降序"""
    if not query or not _ensure():
        return []
    vocab = _META["vocab"]
    idf = np.array(_META["idf"], dtype=np.float32)
    q = vectorize_query(query, vocab, idf)
    if not q.any():
        return []
    scores, ids = _INDEX.search(q.reshape(1, -1), min(k, len(_META["chunks"])))
    hits = []
    for score, idx in zip(scores[0], ids[0]):
        if idx < 0 or score < MIN_SCORE:
            continue
        chunk = _META["chunks"][idx]
        hits.append({
            "source": chunk["source"],
            "heading": chunk["heading"],
            "text": chunk["text"],
            "score": round(float(score), 4),
        })
    return hits


def main():
    import argparse
    parser = argparse.ArgumentParser(description="RAG 索引与检索")
    parser.add_argument("query", nargs="?", help="检索问题")
    parser.add_argument("--build", action="store_true", help="只建索引")
    parser.add_argument("--rebuild", action="store_true", help="强制重建")
    parser.add_argument("-k", type=int, default=3)
    args = parser.parse_args()

    if args.build or args.rebuild:
        rebuilt = build(force=args.rebuild)
        print(f"索引{'已重建' if rebuilt else '已是最新'}：{KB_DIR}")
        if not args.query:
            return

    if not args.query:
        parser.print_help()
        return

    hits = search(args.query, k=args.k)
    if not hits:
        print("没有命中。先跑 --build，或换一个关键词。")
        return
    for i, hit in enumerate(hits, 1):
        print(f"\n[{i}] score={hit['score']}  {hit['source']} / {hit['heading']}")
        print(hit["text"][:220].replace("\n", " "))


if __name__ == "__main__":
    sys.exit(main())
