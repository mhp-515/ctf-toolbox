"""
最小后端：接收前端上传的文件 → 按选中的工具跑一遍 → 存库 → 返回 JSON

启动：
    cd D:\\ctf_toolbox\\server
    python -m uvicorn main:app --reload --port 8000

接口：
    GET  /api/health    健康检查
    GET  /api/tools     可用工具清单（前端据此渲染复选框，不硬编码）
    POST /api/analyze   上传文件（form-data：file，可选 tools="triage,strings"）
    GET  /api/history   最近的分析记录（?limit=20）
"""
import os
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

import agent
import db
import toolbox

app = FastAPI(title="文件分析工具 API")
db.init_db()  # 启动时建表 / 补列，重复调用无副作用

# 前端跑在 5173，后端跑在 8000 —— 端口不同就叫跨域，不加这个浏览器会拦
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/tools")
def list_tools():
    return {"tools": toolbox.available()}


@app.post("/api/analyze")
async def analyze(
    file: UploadFile = File(...),
    tools: str = Form("triage"),
    mode: str = Form("manual"),
):
    auto = mode == "auto"

    if auto:
        wanted = ["triage"]          # 自动模式下 tools 字段被忽略
    else:
        # 前端传的是 "triage,strings" 这样的逗号串，拆开并校验
        wanted = [t.strip() for t in tools.split(",") if t.strip()]
        if not wanted:
            raise HTTPException(400, "至少选一个工具")
        unknown = [t for t in wanted if t not in toolbox.TOOLS]
        if unknown:
            raise HTTPException(400, f"不认识的工具：{', '.join(unknown)}")

    data = await file.read()

    # 工具只接受文件路径，所以先落到临时文件
    suffix = Path(file.filename or "").suffix or ".bin"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(data)
        tmp_path = tmp.name

    try:
        if auto:
            results, steps = agent.run_agent(tmp_path)
        else:
            results = {name: toolbox.run(name, tmp_path) for name in wanted}
            steps = None
    finally:
        os.unlink(tmp_path)

    # 顶层的 kind/category 只来自 triage，但 flags/embedded 要汇总所有工具
    # —— lsb 挖到的 flag 不该因为"不是 triage 挖的"就丢掉
    top = results.get("triage", {})
    flags, embedded, seen = [], [], set()
    for r in results.values():
        for f in r.get("flags", []):
            if f not in flags:
                flags.append(f)
        for e in r.get("embedded", []):
            key = (e.get("offset"), e.get("name"))
            if key not in seen:
                seen.add(key)
                embedded.append(e)

    result = {
        "filename": file.filename,
        "size": len(data),
        "tools": results,
        "kind": top.get("kind", ""),
        "category": top.get("category", ""),
        "flags": flags,
        "embedded": embedded,
        "next_steps": top.get("next_steps", []),
        "agent": {"steps": steps} if steps is not None else None,
    }
    result["id"] = db.save(file.filename, len(data), result)
    return result


@app.get("/api/history")
def history(limit: int = 20):
    """前端刷新页面后用它把历史拉回来"""
    return {"items": db.recent(limit)}
