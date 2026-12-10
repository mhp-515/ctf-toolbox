"""
SQLite 持久化层：一条分析记录存一行。

为什么用 SQLite 而不是 MySQL：
    零安装。整个数据库就是 server/app.db 一个文件，删掉就等于清空。
    以后要换 MySQL，只要把下面这几个函数的实现换掉，调用的地方一行不用动。

表结构：
    analysis(id, filename, size, kind, category, flags, embedded, raw, created_at)
    flags / embedded 存的是 JSON 字符串（SQLite 没有数组类型），读出来再解码。
"""
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

# 容器里把数据库放到可写卷（/app/data）；本地默认还是 server/app.db
DB_PATH = Path(os.environ.get(
    "CTF_DB_PATH",
    str(Path(__file__).resolve().parent / "app.db"),
))

SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    filename   TEXT    NOT NULL,
    size       INTEGER NOT NULL,
    kind       TEXT,
    category   TEXT,
    flags      TEXT,
    embedded   TEXT,
    raw        TEXT,
    tools      TEXT,
    agent      TEXT,
    created_at TEXT    NOT NULL
);
"""


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row   # 让查询结果能按列名取值：row["kind"]
    return conn


def init_db():
    """建表 + 补列。重复调用是安全的，所以每次启动都调一次。

    这是最小规模的"数据库迁移"：老库没有 tools 列时补上，
    已有数据不动。真实项目里这一步由 alembic 之类的工具管。
    """
    conn = connect()
    try:
        conn.executescript(SCHEMA)  # CREATE TABLE IF NOT EXISTS
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(analysis)")}
        for col in ("tools", "agent"):          # 后加的列都在这儿补
            if col not in cols:
                conn.execute(f"ALTER TABLE analysis ADD COLUMN {col} TEXT")
        conn.commit()
    finally:
        conn.close()


def save(filename, size, result):
    """存一条分析记录，返回新建的 id。

    注意 execute 的参数一律用 ? 占位 —— 直接把变量拼进 SQL 字符串
    就是 SQL 注入，Web 题里天天考的就是这个东西。
    """
    conn = connect()
    try:
        cur = conn.execute(
            """INSERT INTO analysis
               (filename, size, kind, category, flags, embedded, raw, tools, agent, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                filename,
                size,
                result.get("kind", ""),
                result.get("category", ""),
                json.dumps(result.get("flags", []), ensure_ascii=False),
                json.dumps(result.get("embedded", []), ensure_ascii=False),
                (result.get("tools", {}).get("triage", {}) or {}).get("raw", ""),
                json.dumps(result.get("tools", {}), ensure_ascii=False),
                json.dumps(result.get("agent"), ensure_ascii=False),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def recent(limit=20):
    """取最近 limit 条，新的在前。"""
    conn = connect()
    try:
        rows = conn.execute(
            """SELECT id, filename, size, kind, category, flags, embedded, raw, tools, agent, created_at
               FROM analysis ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    out = []
    for row in rows:
        item = dict(row)
        item["flags"] = json.loads(item["flags"] or "[]")
        item["embedded"] = json.loads(item["embedded"] or "[]")
        item["tools"] = json.loads(item["tools"] or "{}")   # 老记录没有这列 -> 空字典
        item["agent"] = json.loads(item["agent"] or "null")  # 手动模式就是 null
        out.append(item)
    return out
