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
import json
import os
import re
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

# 上一次模型调用的原始输出和回退原因（调试用，也用于给用户解释）
LAST = {"raw": "", "fallback": ""}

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
1. 已经挖到 flag 就立刻停（tool 设为 null）。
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


def _plan_for(kind):
    for keywords, plan in PLAN:
        if any(k in kind for k in keywords):
            return plan
    return DEFAULT_PLAN


def rules_decide(state, available):
    """确定性调度：按文件类型排好的顺序，一个个试过去"""
    tried = state["tried"]

    if any(r.get("flags") for r in tried.values()):
        return {"tool": None, "reason": "已经挖到 flag，停手", "source": "rules"}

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


def decide(state, available, tools_desc):
    """先用模型，模型不可用就用规则 —— 并且把"为什么没用上模型"说清楚"""
    decision = llm_decide(state, available, tools_desc)
    if decision:
        return decision

    decision = rules_decide(state, available)
    if LAST["fallback"]:
        decision["reason"] = f"{decision['reason']}（模型回退：{LAST['fallback']}）"
    return decision


def run_agent(path):
    """自动模式的完整流程：triage 定类型，然后一轮轮问"下一步跑什么"

    放在这里而不是 main.py，是为了评测脚本能直接调用，不用起 FastAPI。
    """
    results = {"triage": toolbox.run("triage", path)}   # 类型必须确定，这步不让模型决定
    steps = []
    available = list(toolbox.TOOLS)
    tools_desc = {t["name"]: t["desc"] for t in toolbox.available()}

    for _ in range(MAX_STEPS):
        state = {"kind": results["triage"].get("kind", ""), "tried": results}
        decision = decide(state, available, tools_desc)
        steps.append({
            "tool": decision["tool"],
            "reason": decision["reason"],
            "source": decision["source"],
        })
        if not decision["tool"]:
            break
        results[decision["tool"]] = toolbox.run(decision["tool"], path)

    return results, steps
