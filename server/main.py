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
import base64
import os
import secrets
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import agent
import db
import toolbox

app = FastAPI(title="文件分析工具 API")
db.init_db()  # 启动时建表 / 补列，重复调用无副作用

# 上传上限：50MB。先按 Content-Length 拦一道，读文件时再兜底
MAX_UPLOAD = 50 * 1024 * 1024


# 公网演示时开 Basic Auth：设置 DEMO_PASSWORD 才生效，本地开发不设就不拦
DEMO_USER = os.environ.get("DEMO_USER", "demo")
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "")


@app.middleware("http")
async def basic_auth(request, call_next):
    if not DEMO_PASSWORD:
        return await call_next(request)
    if request.url.path == "/api/health":
        return await call_next(request)

    header = request.headers.get("authorization", "")
    if header.startswith("Basic "):
        try:
            decoded = base64.b64decode(header[6:]).decode("utf-8")
            user, _, password = decoded.partition(":")
            if user == DEMO_USER and secrets.compare_digest(password, DEMO_PASSWORD):
                return await call_next(request)
        except Exception:
            pass

    return JSONResponse(
        {"detail": "需要登录"},
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="ctf-toolbox"'},
    )


@app.middleware("http")
async def limit_upload_size(request, call_next):
    if request.url.path == "/api/analyze":
        raw = request.headers.get("content-length")
        # multipart 有边界和表单字段的开销，留 1MB 余量
        if raw and raw.isdigit() and int(raw) > MAX_UPLOAD + 1024 * 1024:
            return JSONResponse({"detail": "文件过大（上限 50MB）"}, status_code=413)
    return await call_next(request)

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
def analyze(
    file: UploadFile = File(...),
    tools: str = Form("triage"),
    mode: str = Form("manual"),
):
    # 同步端点：FastAPI 会把它放进线程池，子进程不会阻塞事件循环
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

    # 多读 1 字节用来判断是否超限，避免把超大文件整个读进内存
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "文件超过 50MB 限制")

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


# 生产环境：web/dist 存在时由后端托管前端（同源，不用再配 CORS / 反向代理）
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
if WEB_DIST.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIST), html=True), name="web")
