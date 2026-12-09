# -*- coding: utf-8 -*-
"""Self-RAG：检索 → 相关性打分 → 不够就重写查询再检索一次。

和 rag.py 的分工：
    rag.py       检索本身（切分、TF-IDF、FAISS）
    self_rag.py  决定"这次检索靠不靠谱"，不靠谱就换 query 再来

设计取舍：
    - 打分和改写都用一次小模型调用，失败就退回原始结果，不阻断主流程
    - 最多重写 1 次，防止死循环
    - 打分说"全不相关"时保留 top-1 兜底，避免把唯一线索也丢掉
"""
import json
import os
import re
import urllib.request
from pathlib import Path

import rag


def _load_env():
    """直接跑 CLI 时也能读到 .env（agent.py 里有同样的逻辑）"""
    path = Path(__file__).resolve().parent.parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()

API_URL = "https://api.deepseek.com/chat/completions"
MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
TIMEOUT = 20
MAX_REWRITES = 1

GRADE_SYSTEM = """你是检索结果的相关性评审。给定一个问题和若干资料片段，
判断每条资料是否与问题相关。

判断从宽：只要资料包含与问题相关的关键词、工具名或语义，就算相关；
不要因为资料不完整、只覆盖一部分就判不相关。

只输出一个 JSON 对象，不要解释：
{"relevant": [编号, ...]}

编号从 1 开始。都不相关就输出 {"relevant": []}。"""

REWRITE_SYSTEM = """你是 CTF 文件分析助手。把下面的检索问题改写成更适合
知识库检索的短查询：保留文件类型、工具名、关键术语，去掉口语和多余修饰。

只输出一行查询，不要引号，不要解释。"""


def _chat(system, user, max_tokens=800):
    # 注意：deepseek-flash 是推理模型，reasoning_content 也占 max_tokens。
    # 设小了会把 content 挤成空串（实测 120 就会），所以这里给足。
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        return None
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return body["choices"][0]["message"].get("content", "")
    except Exception:
        return None


def grade_hits(query, hits):
    """让模型逐条判断相关性，返回 (保留的 hits, 统计)"""
    if not hits:
        return [], {"graded": False, "before": 0, "after": 0}

    listing = "\n\n".join(
        f"[{i}] {h.get('heading', '')}\n{h.get('text', '')[:250]}"
        for i, h in enumerate(hits, 1)
    )
    content = _chat(GRADE_SYSTEM, f"问题：{query}\n\n资料：\n{listing}", max_tokens=800)
    if not content:
        return hits, {"graded": False, "before": len(hits), "after": len(hits)}

    match = re.search(r"\{.*\}", content, re.S)
    if not match:
        return hits, {"graded": False, "before": len(hits), "after": len(hits)}
    try:
        data = json.loads(match.group(0))
        keep = {int(i) for i in data.get("relevant", [])}
    except (json.JSONDecodeError, ValueError, TypeError):
        return hits, {"graded": False, "before": len(hits), "after": len(hits)}

    kept = [h for i, h in enumerate(hits, 1) if i in keep]

    # 词面 top-1 永远保留：打分模型有噪声（实测会把最相关的“什么时候跑”判掉），
    # 不能让它把唯一的强线索删了。
    if hits and all(h is not hits[0] for h in kept):
        kept = [hits[0]] + kept

    if not kept:
        kept = hits[:1]
        return kept, {"graded": True, "before": len(hits), "after": 1, "fallback_top1": True}
    return kept, {"graded": True, "before": len(hits), "after": len(kept),
                  "top1_kept": True}


def rewrite_query(query, context=""):
    """把检索问题改写成更短、更关键词化的查询；失败就返回原 query"""
    content = _chat(
        REWRITE_SYSTEM,
        f"原问题：{query}\n文件类型：{context or '未知'}\n改写：",
        max_tokens=600,
    )
    if not content:
        return query
    line = content.strip().splitlines()[0].strip().strip('"').strip("'")
    return line[:120] or query


def retrieve(query, k=3, context=""):
    """Self-RAG 主流程，返回 (hits, trace)"""
    trace = {"queries": [query], "rewrites": 0}

    hits = rag.search(query, k=k)
    trace["initial_hits"] = len(hits)
    hits, grade_stat = grade_hits(query, hits)
    trace["grade"] = grade_stat
    trace["after_grade"] = len(hits)

    if not hits and trace["rewrites"] < MAX_REWRITES:
        new_query = rewrite_query(query, context)
        if new_query and new_query != query:
            trace["rewrites"] += 1
            trace["queries"].append(new_query)
            hits = rag.search(new_query, k=k)
            hits, grade_stat = grade_hits(new_query, hits)
            trace["grade"] = grade_stat
            trace["after_grade"] = len(hits)

    trace["final_hits"] = len(hits)
    return hits, trace


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Self-RAG 检索演示")
    parser.add_argument("query")
    parser.add_argument("-k", type=int, default=3)
    parser.add_argument("--context", default="")
    args = parser.parse_args()

    hits, trace = retrieve(args.query, k=args.k, context=args.context)
    print("trace:", json.dumps(trace, ensure_ascii=False))
    for i, hit in enumerate(hits, 1):
        print(f"\n[{i}] score={hit['score']}  {hit['source']} / {hit['heading']}")
        print(hit["text"][:200].replace("\n", " "))


if __name__ == "__main__":
    main()
