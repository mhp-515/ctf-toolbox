# -*- coding: utf-8 -*-
"""
调度器：决定"下一步跑哪个工具"。

同一个接口，两套实现：

    rules_decide(...)   确定性规则。零成本、可复现、出错也看不懂（但不会静默错）
    llm_decide(...)     调 DeepSeek 看摘要做判断。需要 DEEPSEEK_API_KEY

默认用规则；设了 key 才用模型。**模型永远只是候选，失败就回落到规则**——
一个连不上外网的下午，工具链还得能跑。

返回统一的形状：
    {"tool": "strings" 或 None, "reason": "为什么", "source": "rules" | "llm"}

tool 为 None 表示"可以收工了"。
"""
import datetime
import json
import os
import re
import time
import urllib.request
from pathlib import Path

import toolbox


def _load_env():
    """没装 python-dotenv，就自己读仓库根目录的 .env。

    只补环境里还没有的变量（setdefault），所以命令行 export 的优先级更高。
    """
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

API_URL = "https://api.deepseek.com/chat/completions"   # OpenAI 兼容格式
MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
TIMEOUT = 20

MAX_STEPS = 5

# 决策方式：hybrid = 规则快通道 + 原生 function calling（默认）
#           fc = 纯模型；json = 旧版让模型输出 JSON；rules = 纯规则
# 用环境变量切换，评测时几组对照不用改代码
DECISION_MODE = os.environ.get("AGENT_DECISION", "hybrid")

# 知识库检索模式：off（默认）/ basic（检索一次）/ self（检索 + 打分 + 重写）
_AGENT_RAG = os.environ.get("AGENT_RAG", "0")
RAG_MODE = {"1": "basic", "basic": "basic", "self": "self"}.get(_AGENT_RAG, "off")

# 上一次模型调用的原始输出和回退原因（调试用，也用于给用户解释）
LAST = {"raw": "", "fallback": ""}

# 回退失败的结构化日志：降级可以，但不能静默（CRAKEN 的 decomposer error track 同理）
FAIL_LOG = Path(__file__).resolve().parent.parent / "data" / "logs" / "agent_failures.jsonl"
FAIL_LOG_MAX_BYTES = 2 * 1024 * 1024


def _log_failure(state, decision, note="model_fallback"):
    """把回退时的现场写进 JSONL；任何异常都不能影响主流程"""
    try:
        FAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
        if FAIL_LOG.exists() and FAIL_LOG.stat().st_size > FAIL_LOG_MAX_BYTES:
            FAIL_LOG.replace(FAIL_LOG.with_name(FAIL_LOG.name + ".1"))

        record = {
            "ts": datetime.datetime.now().isoformat(timespec="seconds"),
            "mode": DECISION_MODE,
            "rag": RAG_MODE,
            "kind": state.get("kind", ""),
            "tried": summarize(state.get("tried", {})),
            "fallback": LAST.get("fallback", ""),
            "model_raw": (LAST.get("raw") or "")[:1000],
            "decision": {
                "tool": decision.get("tool"),
                "reason": decision.get("reason", ""),
                "source": decision.get("source", ""),
            },
            "note": note,
        }
        with FAIL_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass

# 按文件类型排的"常规顺序"—— 这就是 docs/调用逻辑.md 里那张决策树的代码版
PLAN = [
    (("PNG", "JPEG", "GIF", "BMP", "PSD", "图片"), ["strings", "carve", "unpack", "lsb"]),
    (("ZIP", "RAR", "7z", "GZIP"),                ["unpack", "strings"]),
    (("Windows 程序", "Linux 程序", "程序"),        ["strings"]),
]
DEFAULT_PLAN = ["strings"]

# 把规则里的先验也交给模型一份：不给它的话，它面对 PNG 会乱序试工具，
# 实测每条样本多花 1~2 步。给了之后它仍然可以偏离，只是有了默认起手式。
SYSTEM_PROMPT = """你是一个文件分析调度器。你只能从给定工具里选下一个要跑的工具，不能选已经跑过的，也不能编造工具名。

原则：
1. 已经挖到**确认的** flag（lsb / unpack / carve 报的）就立刻停（tool 设为 null）；
   triage / strings 报的只是候选，文件里可能埋了诱饵，要继续验证。
2. 优先跑最可能出结果、最便宜的工具，不要一次把所有工具都跑一遍。
3. 只根据给你的摘要判断，不要猜测文件内容。
4. 每多跑一个工具就多一次等待，能用一步解决的别用三步。

常见套路（参考，不是硬规则）：
- 图片（PNG/JPEG/BMP/PSD）：strings → carve → unpack → lsb。
  carve 挖出 ZIP 就立刻 unpack；lsb 要逐像素扫描，最慢，放到最后。
- 压缩包（ZIP/RAR/7z/GZIP）：unpack → strings。
- 可执行文件（PE/ELF）：strings 基本能定胜负，没必要把图片工具也跑一遍。

只输出一个 JSON 对象，不要任何解释文字：
{"tool": "<工具名>" 或 null, "reason": "<一句话，20 字以内>"}"""


FC_SYSTEM_PROMPT = """你是文件分析调度器。每次只调用一个函数，不要输出普通文字。

规则：
1. 已经挖到**确认的** flag（lsb / unpack / carve 报的）就调用 finish；
   triage / strings 报的只是候选，文件里可能埋了诱饵，要继续验证。
2. 不要调用已经跑过的工具。
3. 优先便宜、可能出结果的工具，能用一步解决别用三步。
4. 只能从提供的函数里选，不要编造工具名。
5. 文件结构不明或 triage 报了嵌套文件时，优先确认结构（triage / unpack）。
6. 在 reason 参数里写一句为什么选它。"""


def _fc_schemas(candidates, tools_desc):
    """把候选工具转成 OpenAI 兼容的 function schema，再加一个 finish 让模型能主动收工"""
    schemas = []
    for name in candidates:
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": tools_desc.get(name, ""),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": "一句话说明为什么选它（20 字以内）",
                        }
                    },
                    "required": [],
                },
            },
        })
    schemas.append({
        "type": "function",
        "function": {
            "name": "finish",
            "description": "已经挖到 flag，或剩余工具都不该再跑时调用，结束分析",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "一句话说明为什么结束"}
                },
                "required": [],
            },
        },
    })
    return schemas


def _post_chat(payload, key, timeout=TIMEOUT):
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def llm_decide_fc(state, available, tools_desc):
    """原生 function calling：模型必须选一个工具或 finish。

    和 llm_decide 的区别：不靠提示词约束 JSON 格式，工具清单走 API 的 tools 字段。
    """
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        LAST["fallback"] = "没设置 DEEPSEEK_API_KEY"
        return None

    candidates = [n for n in available if n not in state["tried"]]
    if not candidates:
        return {"tool": None, "reason": "工具都跑过了", "source": "rules"}

    user = {
        "文件类型": state.get("kind", ""),
        "已跑过的工具": summarize(state["tried"]),
        "还没跑的工具": {n: tools_desc.get(n, "") for n in candidates},
        "剩余可跑步数": MAX_STEPS - len(state["tried"]),
    }
    if state.get("rag"):
        user["参考资料"] = [
            {"source": r.get("source", ""), "heading": r.get("heading", ""),
             "text": r.get("text", "")[:300]}
            for r in state["rag"]
        ]

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": FC_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
        ],
        "tools": _fc_schemas(candidates, tools_desc),
        # 你的模型实测：auto 会直接输出文字，required 才稳定返回 tool_calls
        "tool_choice": "required",
        "temperature": 0,
        "max_tokens": 300,
    }

    try:
        body = _post_chat(payload, key)
        message = body["choices"][0]["message"]
        calls = message.get("tool_calls") or []
    except Exception as e:   # 网络/额度/格式问题一律回落
        LAST["fallback"] = f"请求失败（{type(e).__name__}）"
        return None

    if not calls:
        LAST["fallback"] = "模型没有返回 tool_calls"
        return None

    call = calls[0]
    function = call.get("function") or {}
    name = function.get("name", "")
    # 不同 provider 对 arguments 的返回类型不一致：可能是 JSON 字符串，也可能已经是 dict。
    # SWE-agent #1430 就踩过这个坑（只处理字符串分支会 NameError）。
    raw_args = function.get("arguments")
    if isinstance(raw_args, dict):
        args = raw_args
    elif isinstance(raw_args, str) and raw_args.strip():
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError:
            args = {}
    else:
        args = {}
    reason = args.get("reason", "") if isinstance(args, dict) else ""
    LAST["raw"] = json.dumps(call, ensure_ascii=False)

    if name == "finish":
        LAST["fallback"] = ""
        return {"tool": None, "reason": reason or "模型判断可以结束", "source": "llm-fc"}

    if name not in candidates:
        LAST["fallback"] = f"模型选了不可用的工具：{name!r}"
        return None

    LAST["fallback"] = ""
    return {"tool": name, "reason": reason or f"模型选择 {name}", "source": "llm-fc"}


def _plan_for(kind):
    for keywords, plan in PLAN:
        if any(k in kind for k in keywords):
            return plan
    return DEFAULT_PLAN


# 这两个工具报的 flag 只能算"候选"：文件里可能同时埋了诱饵
CANDIDATE_TOOLS = {"triage", "strings"}


def _confirmed_flags(tried):
    """lsb / unpack / carve 报的 flag 才算确认；triage/strings 的可能是诱饵"""
    flags = []
    for name, result in tried.items():
        if name in CANDIDATE_TOOLS:
            continue
        flags.extend(result.get("flags") or [])
    return flags


def rules_decide(state, available):
    """确定性调度：按文件类型排好的顺序，一个个试过去"""
    tried = state["tried"]

    if _confirmed_flags(tried):
        return {"tool": None, "reason": "已经挖到确认的 flag，停手", "source": "rules"}

    # 这条规则是"模型发现了规则漏什么"的产物（见 README「自动调度」一节）：
    # 只要 triage 报了嵌套文件，就别按文件类型的常规顺序走 —— 那套顺序是给
    # "文件本身就是题"准备的。实测 PE + 附加 ZIP 时，PLAN 只安排 strings，
    # 扫不到 deflate 里的 flag，然后安静地收工。
    embedded = (tried.get("triage") or {}).get("embedded") or []
    if embedded and "unpack" in available and "unpack" not in tried:
        return {
            "tool": "unpack",
            "reason": f"triage 报了 {len(embedded)} 处嵌套文件，先展开看内容",
            "source": "rules",
        }

    plan = _plan_for(state.get("kind", ""))
    for name in plan:
        if name in available and name not in tried:
            return {
                "tool": name,
                "reason": f"{state.get('kind') or '未知类型'} 的常规顺序：{' → '.join(plan)}",
                "source": "rules",
            }
    return {"tool": None, "reason": "相关工具都试过了，没有新线索", "source": "rules"}


def summarize(results):
    """把工具结果压成几十个 token 的摘要 —— 模型只看这个，不看原始输出"""
    out = {}
    for name, r in results.items():
        item = {"ok": r.get("ok", True), "flags": r.get("flags", [])}
        if "count" in r:
            item["count"] = r["count"]
        if name == "triage":
            item["kind"] = r.get("kind", "")
            item["category"] = r.get("category", "")
            item["embedded"] = len(r.get("embedded", []))
        out[name] = item
    return out


def _extract_json(text):
    """模型偶尔会在 JSON 外面裹一层文字，这里把第一个完整对象抠出来"""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def llm_decide(state, available, tools_desc):
    """调 DeepSeek 决策。任何一步失败都返回 None，由调用方回落到规则。"""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        LAST["fallback"] = "没设置 DEEPSEEK_API_KEY"
        return None

    user = {
        "文件类型": state.get("kind", ""),
        "已跑过的工具": summarize(state["tried"]),
        "还没跑的工具": tools_desc,
        "剩余可跑步数": MAX_STEPS - len(state["tried"]),
    }
    if state.get("rag"):
        user["参考资料"] = [
            {"source": r.get("source", ""), "heading": r.get("heading", ""),
             "text": r.get("text", "")[:300]}
            for r in state["rag"]
        ]

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
        ],
        "temperature": 0,
        # 这个模型是推理模型：会先输出一段 reasoning_content，再输出 content。
        # max_tokens 是两者之和，设小了会把 JSON 截断在半截（实测 120 就会）。
        "max_tokens": 1000,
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
        content = body["choices"][0]["message"]["content"]
    except Exception as e:   # 网络/额度/格式问题一律回落，不在业务里抛
        LAST["fallback"] = f"请求失败（{type(e).__name__}）"
        return None

    LAST["raw"] = content
    data = _extract_json(content)
    if not data:
        LAST["fallback"] = f"模型没输出合法 JSON：{content[:60]}"
        return None

    tool = data.get("tool")
    # 模型可能编一个不存在的工具名，或者挑一个已经跑过的 —— 都要挡住
    if tool is not None and (tool not in available or tool in state["tried"]):
        LAST["fallback"] = f"模型选了不可用的工具：{tool!r}"
        return None

    LAST["fallback"] = ""
    return {"tool": tool, "reason": data.get("reason", ""), "source": "llm"}


def high_conf_rule(state, available):
    """高置信度快通道：只拦两种规则判断得死、模型实测会漏的情况。

    这条路径零成本、零延迟，而且不依赖模型 —— 评测里 nested_1 就是模型
    明明看到 triage 报了嵌套文件，还是去跑 strings/carve/lsb 导致漏解。
    """
    tried = state["tried"]

    if _confirmed_flags(tried):
        return {"tool": None, "reason": "已经挖到确认的 flag，停手", "source": "rules-fast"}

    embedded = (tried.get("triage") or {}).get("embedded") or []
    if embedded and "unpack" in available and "unpack" not in tried:
        return {
            "tool": "unpack",
            "reason": f"triage 报了 {len(embedded)} 处嵌套文件，先展开看内容",
            "source": "rules-fast",
        }
    return None


def decide(state, available, tools_desc):
    """按 DECISION_MODE 选决策方式；模型不可用就用规则，并说明为什么"""
    if DECISION_MODE == "rules":
        return rules_decide(state, available)

    if DECISION_MODE == "hybrid":
        fast = high_conf_rule(state, available)
        if fast:
            return fast

    if DECISION_MODE == "json":
        decision = llm_decide(state, available, tools_desc)
    else:
        decision = llm_decide_fc(state, available, tools_desc)

    if decision:
        return decision

    decision = rules_decide(state, available)
    if LAST["fallback"]:
        decision["reason"] = f"{decision['reason']}（模型回退：{LAST['fallback']}）"
        _log_failure(state, decision)
    return decision


def _rag_query(triage, path):
    """用 triage 的结果拼检索 query：类型 + 题型 + 嵌套文件名 + 后缀"""
    parts = [triage.get("kind", ""), triage.get("category", "")]
    embedded = triage.get("embedded") or []
    if embedded:
        parts.append("嵌套文件 " + " ".join(str(e.get("name", "")) for e in embedded))
    suffix = Path(path).suffix.lstrip(".")
    if suffix:
        parts.append(suffix)
    return " ".join(p for p in parts if p).strip()


def run_agent(path):
    """自动模式的完整流程：triage 定类型，然后一轮轮问"下一步跑什么"

    放在这里而不是 main.py，是为了评测脚本能直接调用，不用起 FastAPI。
    每一步记录决策耗时和工具执行耗时，用于评测 p50/p95 延迟。
    """
    total_start = time.perf_counter()

    triage_start = time.perf_counter()
    results = {"triage": toolbox.run("triage", path)}   # 类型必须确定，这步不让模型决定
    triage_ms = round((time.perf_counter() - triage_start) * 1000, 1)

    steps = []
    available = list(toolbox.TOOLS)
    tools_desc = {t["name"]: t["desc"] for t in toolbox.available()}

    rag_refs = []
    rag_ms = 0.0
    rag_trace = {}
    rag_loaded = False

    for _ in range(MAX_STEPS):
        state = {
            "kind": results["triage"].get("kind", ""),
            "tried": results,
            "rag": rag_refs,
        }

        # 惰性检索：只有确实要问模型时才查知识库。
        # 规则快通道能直接收工的样本（已挖到 flag / triage 报嵌套）不该付检索延迟。
        fast = high_conf_rule(state, available) if DECISION_MODE == "hybrid" else None
        if fast is not None:
            decision = fast
            decide_ms = 0.0
        else:
            if RAG_MODE != "off" and not rag_loaded:
                rag_start = time.perf_counter()
                query = _rag_query(results["triage"], path)
                try:
                    if RAG_MODE == "self":
                        import self_rag
                        rag_refs, rag_trace = self_rag.retrieve(
                            query, k=3, context=results["triage"].get("category", "")
                        )
                    else:
                        import rag as rag_mod
                        rag_refs = rag_mod.search(query, k=3)
                except Exception as e:
                    # 知识库没建好 / faiss 没装 / 模型挂了，都不影响主流程
                    rag_refs = []
                    rag_trace = {"error": type(e).__name__}
                rag_ms = round((time.perf_counter() - rag_start) * 1000, 1)
                rag_loaded = True
                state["rag"] = rag_refs

            decide_start = time.perf_counter()
            decision = decide(state, available, tools_desc)
            decide_ms = round((time.perf_counter() - decide_start) * 1000, 1)

        step = {
            "tool": decision["tool"],
            "reason": decision["reason"],
            "source": decision["source"],
            "decide_ms": decide_ms,
            "run_ms": 0.0,
        }
        steps.append(step)
        if not decision["tool"]:
            break

        run_start = time.perf_counter()
        results[decision["tool"]] = toolbox.run(decision["tool"], path)
        step["run_ms"] = round((time.perf_counter() - run_start) * 1000, 1)

    LAST["timing"] = {
        "mode": DECISION_MODE,
        "rag": RAG_MODE,
        "rag_ms": rag_ms,
        "rag_hits": len(rag_refs),
        "rag_trace": rag_trace,
        "triage_ms": triage_ms,
        "total_ms": round((time.perf_counter() - total_start) * 1000, 1),
        "steps": steps,
    }
    return results, steps
