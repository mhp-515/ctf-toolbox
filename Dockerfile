# syntax=docker/dockerfile:1

# ---------- 1. 构建前端 ----------
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
# 空字符串 = 同源，由 FastAPI 托管 web/dist
ARG VITE_API_BASE=""
ENV VITE_API_BASE=$VITE_API_BASE
RUN npm run build

# ---------- 2. 运行时 ----------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CTF_DB_PATH=/app/data/app.db \
    AGENT_DECISION=hybrid \
    AGENT_RAG=basic

WORKDIR /app

# 非 root 运行
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY tools/ tools/
COPY server/ server/
COPY knowledge/ knowledge/
COPY --from=web /web/dist web/dist

# 只有数据卷可写：SQLite、RAG 索引、失败日志都落在 /app/data
RUN mkdir -p /app/data/logs && chown -R appuser:appuser /app/data

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2).status == 200 else 1)"

WORKDIR /app/server
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
