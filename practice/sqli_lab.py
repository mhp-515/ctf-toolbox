# -*- coding: utf-8 -*-
"""本地 SQL 注入靶场（数字型注入，零依赖）

启动:
    python sqli_lab.py

访问:
    http://127.0.0.1:8000/?id=1     正常查询
    http://127.0.0.1:8000/?id=1 AND 1=1   恒真
    http://127.0.0.1:8000/?id=1 AND 1=2   恒假（结果不同 → 注入点）

flag 藏在 users 表的 secret 字段里，用 sqlmap 挖出来。
"""
import http.server
import sqlite3
import urllib.parse

# 内存数据库（重启靶场会重置，flag 固定不变）
conn = sqlite3.connect(":memory:")
conn.execute("CREATE TABLE users(id INTEGER, username TEXT, password TEXT, secret TEXT)")
conn.execute("INSERT INTO users VALUES (1, 'admin', 'admin123', 'flag{sql1_1nj3ct10n_m4st3r}')")
conn.execute("INSERT INTO users VALUES (2, 'guest', 'guest', 'no_flag_here')")
conn.execute("INSERT INTO users VALUES (3, 'root', 'toor', 'another_secret')")

PORT = 8000


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.urlparse(self.path)
        if q.path != "/":
            self.send_response(404)
            self.end_headers()
            return
        rid = urllib.parse.parse_qs(q.query).get("id", ["1"])[0]

        # ↓↓↓ 漏洞点：参数直接拼进 SQL，没做任何过滤
        # 注意：正常查询故意只 SELECT id, username —— flag 在 secret 字段，
        # 必须靠注入（sqlmap --dump 或 UNION）才能读到
        query = f"SELECT id, username FROM users WHERE id={rid}"
        try:
            cur = conn.execute(query)
            rows = cur.fetchall()
        except Exception as e:
            # 报错回显（帮 sqlmap 走 error-based，检测更快）
            body = f"<pre>SQL ERROR: {e}</pre>".encode()
            self._reply(body)
            return

        if rows:
            body = "".join(
                f"<p>id={r[0]}  name={r[1]}</p>" for r in rows
            ).encode()
        else:
            body = b"<p>no result</p>"
        self._reply(body)

    def _reply(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass  # 关掉访问日志，保持干净


if __name__ == "__main__":
    print(f"[*] SQL 注入靶场已启动: http://127.0.0.1:{PORT}/?id=1")
    print(f"[*] 漏洞点: id 参数（数字型注入）")
    print(f"[*] Ctrl+C 停止")
    http.server.HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
