# -*- coding: utf-8 -*-
"""检索质量评测：recall@k / MRR，基于 practice/rag_queries.json 的人工标注。

用法：
    cd D:\\ctf_toolbox
    python practice/eval_rag.py            # 默认 k=3
    python practice/eval_rag.py -k 5

指标：
    recall@k = 命中的标注文档数 / 该 query 的标注文档总数，再对所有 query 平均
    MRR      = 第一个相关文档排名的倒数平均（1/rank）
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "server"))

import rag  # noqa: E402


def load_queries():
    path = HERE / "rag_queries.json"
    return json.loads(path.read_text(encoding="utf-8"))


def eval_retrieval(k=3):
    queries = load_queries()
    rag.build()  # 确保索引最新

    recalls, mrrs = [], []
    rows = []
    for q in queries:
        hits = rag.search(q["query"], k=k)
        hit_sources = [h["source"] for h in hits]
        relevant = q["relevant"]

        # 去重：同一文档命中多次只算一次
        found = {s for s in hit_sources if s in relevant}
        recall = len(found) / len(relevant) if relevant else 0.0
        recalls.append(recall)

        # MRR：第一个命中标注文档的位置
        rank = next((i + 1 for i, s in enumerate(hit_sources) if s in relevant), 0)
        mrr = 1.0 / rank if rank else 0.0
        mrrs.append(mrr)

        rows.append((q["query"], relevant, hit_sources, recall, mrr))

    # 打印表格
    head = f"{'问题':<26} {'应命中':<40} {'实际命中(k={})'.format(k):<40} recall  MRR"
    print(head)
    print("-" * 120)
    for query, relevant, hit_sources, recall, mrr in rows:
        print(f"{query:<26} {','.join(relevant):<40} "
              f"{','.join(hit_sources):<40} {recall:.2f}   {mrr:.2f}")

    avg_recall = sum(recalls) / len(recalls) if recalls else 0
    avg_mrr = sum(mrrs) / len(mrrs) if mrrs else 0
    print("-" * 120)
    print(f"平均 recall@{k} = {avg_recall:.3f}")
    print(f"平均 MRR      = {avg_mrr:.3f}")


def main():
    k = 3
    if "-k" in sys.argv:
        i = sys.argv.index("-k")
        if i + 1 < len(sys.argv):
            k = int(sys.argv[i + 1])
    eval_retrieval(k)


if __name__ == "__main__":
    main()
