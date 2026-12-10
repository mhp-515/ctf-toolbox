# CTF Toolbox

一套面向 CTF **Misc / 隐写 / 数据安全** 题的确定性工具层：五个自写的命令行工具、一套可复现的练习题生成器、一份配套的分流决策树，外面套了一个最小可用的 Web 界面（Vue 3 + FastAPI + SQLite）。它同时是**给 LLM Agent 配工具层**的一个最小完整案例——CTF 只是验证场景，架构本身与领域无关。

> A deterministic tool layer for CTF misc & steganography challenges, and a minimal case study in tool design for LLM agents.
> Python 3.8+。除 `lsb.py` 需要 [Pillow](https://pypi.org/project/Pillow/) 外，其余工具纯标准库。

---

## 为什么写这个

Misc 题最常见的卡点不是"解不出来"，而是**拿到文件不知道第一步该干什么**。现成工具不是没有，问题在于：

- 重量级工具（binwalk / foremost / steghide）在 Windows 上装起来麻烦；
- 默认输出会把真正有用的那几行埋在几百行噪音里。

所以这里按"一个问题一个工具"的粒度重写，目标是**跑完一条命令就能判断有没有货**。

设计原则：

1. **零配置**：`python xxx.py 文件` 直接跑，不需要写配置文件；
2. **输出即结论**：过滤编译器样板串和随机噪音，flag 候选排在最前面；
3. **可验证**：练习题由脚本生成、flag 已知，可以随时自测工具是否还有效。

---

## 作为 Agent 工具层的设计

如果把这个仓库对着一套"模型 + 工具"的系统重新看，它要回答的其实是 agent 工程里最核心的那个问题：

> **哪些步骤必须交给代码保证正确性，哪些可以交给模型去判断？**

这里的答案是一条明确的分界线：

| 层 | 在本仓库里的实现 | 为什么这样分工 |
|---|---|---|
| **路由** | `triage.py` 按魔数和字符集分类 | 分类规则是确定的。让模型判断"这是个什么文件"，既慢又可能编；代码判断是零成本且可复现的 |
| **确定性工具** | `strings` / `carve` / `lsb` | 输入固定、输出可判定。这类任务交给模型只会引入随机性——`lsb.py` 的自动模式穷举 15 种组合，比让 LLM 猜该用哪个通道可靠得多 |
| **调度策略** | [docs/调用逻辑.md](docs/调用逻辑.md) 的决策树 | 把"下一步该干什么"写成显式规则，而不是埋在 prompt 里 |
| **兜底** | 工具全部失效时才交给 LLM | 模型的价值在**理解**（判断图片画的是什么、题目想考什么），不在执行 |

这条分界线的依据不是"模型行不行"，而是**错误的代价**：
- 分类和匹配类操作，模型出错是**静默**的（给你一个看起来合理的错误答案），代码出错是**响亮**的（抛异常或者搜不到）；
- 只要存在一个确定性的判定方式，就应该用代码实现，把模型的调用额度留给真正需要理解的部分。

这条分界线在代码里的落点是 [`server/toolbox.py`](server/toolbox.py)：每个工具登记 `label / desc / argv / parse` 四项，加一个新工具不用改后端路由，页面上会自动多出一个复选框。**工具清单是数据，调度是代码，模型不在里面**——这是接 LLM 之前应该先有的东西。

同样的结构可以直接搬到别的领域：

```
输入 → [确定性路由] → [确定性工具链] → 未解决? → [模型理解] → 回到路由
```

把 `triage.py` 换成日志分类器、把 `carve.py` 换成数据提取器，架构一行都不用改。CTF 之所以适合做验证场景，是因为它有**明确的标准答案**——flag 挖出来就是挖出来了，能不能跑通一眼就能判断，这让工具层的正确性可以被自动检验。

---

## 目录结构

```
.
├── Dockerfile                  # 多阶段构建：Node 编前端 → Python 运行时
├── docker-compose.yml          # 只读根文件系统 + 数据卷 + 资源限制
├── requirements.txt            # 运行时依赖（含 faiss-cpu）
├── tools/                      # 工具层：每个都是独立命令行程序
│   ├── triage.py               # 拿到东西先跑它：判类型 + 告诉下一步调谁
│   ├── strings.py              # 抠字符串 + 滤噪音 + 标注 flag 候选
│   ├── carve.py                # 找出文件里嵌套的其他文件
│   ├── lsb.py                  # 从像素最低位挖 LSB 隐写
│   └── unpack.py               # 在内存里安全展开 ZIP（防 zip slip / 炸弹）
├── server/                     # 接口层：FastAPI
│   ├── main.py                 # 路由 + 参数校验 + 结果汇总
│   ├── agent.py                # 调度器：rules / fc / hybrid，模型失败自动回落规则
│   ├── toolbox.py              # 工具注册表 + 子进程执行 + 输出解析
│   ├── rag.py                  # 知识库切分 + TF-IDF + FAISS 检索
│   ├── demo_agent.py           # 命令行跑一遍自动分析，打印每步来源与耗时
│   └── db.py                   # SQLite 持久化（零安装，就是 app.db 一个文件）
├── web/                        # 界面层：Vue 3 + Vite
│   └── src/App.vue             # 上传、勾选工具、历史列表、按工具分块展示
├── practice/                   # 练习题生成器与评测
│   ├── gen.py                  # 编码题：base64 / hex / 套娃
│   ├── gen_misc.py             # 文件尾追加题
│   ├── gen_nested.py           # 嵌套压缩包题（可指定 flag 和文件名）
│   ├── gen_lsb.py              # LSB 隐写题（可指定 flag 和文件名）
│   ├── gen_exezip.py           # exe 尾部贴 ZIP：专门用来打规则先验的脸
│   ├── eval.py                 # 评测：用已知答案的样本量工具层解出率 + 调度器对照
│   ├── sqli_lab.py             # 本地 SQL 注入靶场
│   └── portswigger_sqli_solutions.md   # PortSwigger 注入实验的解题笔记
├── knowledge/                  # RAG 知识库：工具用法、题型套路、失败模式
├── samples/                    # 已生成的练手样本
└── docs/
    ├── 作战手册.md              # 各类题的完整打法
    └── 调用逻辑.md              # 分流决策树：什么情况调什么工具
```

四层之间靠约定连接，不靠互相知道：`main.py` 不知道界面长什么样，`tools/*.py` 不知道有后端——你在终端里敲 `python tools/strings.py x.png` 和通过页面点按钮，跑的是同一份代码。

---

## 快速开始

### 命令行（只需 Python）

```bash
pip install pillow          # 只有 lsb.py / gen_lsb.py 需要
pip install faiss-cpu       # 只有知识库检索（RAG）需要，可选

python tools/triage.py samples/nested2.png    # 先判类型
python tools/strings.py 你的样本.exe -f       # 只看 flag 候选（二进制样本需自备）
python tools/carve.py samples/nested2.png -x  # 抠出嵌套文件
python tools/lsb.py samples/lsb1.png          # 自动暴力试 LSB 组合
python tools/unpack.py samples/nested2.png    # 直接展开里面的 ZIP
```

### 网页版（拖文件 → 勾工具 → 看结果，记录自动存库）

需要两个终端窗口，**先起后端**：

```bash
# 窗口 1
pip install fastapi uvicorn python-multipart
cd server && python -m uvicorn main:app --reload --port 8000

# 窗口 2
cd web && npm install && npm run dev
```

然后浏览器打开 <http://localhost:5173>。

```
浏览器 (5173)
   │  POST /api/analyze
   ▼
web/ ── Vue 3 ──► server/main.py ── FastAPI (8000)
                       ├─► server/toolbox.py ──子进程──► tools/*.py
                       └─► server/db.py ──► server/app.db (SQLite)
```

接口一共四个：`GET /api/health`、`GET /api/tools`（工具清单，前端据此渲染复选框）、`POST /api/analyze`（上传文件，可选 `tools=triage,strings`）、`GET /api/history`。

---

## 部署（Docker）

### 一键启动

```bash
cp .env.example .env          # 填 DEEPSEEK_API_KEY（可选，没有就纯规则）
docker compose up --build -d
# 打开 http://localhost:8000
```

前端在构建阶段打包成静态文件，由 FastAPI **同源托管**；不需要 nginx，也不会有 CORS 问题。

公网演示前在 `.env` 里加一行密码，开启 Basic Auth（不设则不拦）：

```bash
DEMO_USER=demo
DEMO_PASSWORD=change-me
```

### 镜像里的安全措施

- 多阶段构建：Node 22 编前端 → Python 3.12 运行时
- 非 root（uid 10001）
- 只读根文件系统 + `tmpfs /tmp` + `cap_drop: ALL` + `no-new-privileges`
- 只有 `/app/data` 卷可写（SQLite、RAG 索引、失败日志）
- 资源限制：1GB 内存 / 2 CPU
- 健康检查：`/api/health`

### 不起容器也能跑生产形态

```bash
cd web && VITE_API_BASE="" npm run build
cd ../server && python -m uvicorn main:app --port 8000
```

### 架构

```
浏览器
  │  GET /        → web/dist（StaticFiles，同源）
  │  GET /api/*   → main.py
  ▼
FastAPI
  ├─ /api/analyze → agent.py ──► toolbox.py ──► tools/*.py（子进程）
  │                     └─────► rag.py / self_rag.py ──► knowledge/ + FAISS(data/rag)
  ├─ /api/tools /api/history → db.py → SQLite(data/app.db)
  └─ /api/health
```

## 工具说明

### `triage.py` —— 先判类型

```bash
python tools/triage.py http://example.com     # 链接
python tools/triage.py samples/nested2.png    # 文件
python tools/triage.py "ZmxhZ3t4eH0="         # 一串文字
```

按魔数和字符集判断输入属于哪一类，直接告诉你下一步该跑哪个工具——这是把 [调用逻辑](docs/调用逻辑.md) 里的决策树自动化后的版本。

### `strings.py` —— 抠字符串

```bash
python tools/strings.py 文件 -f              # 只看 flag 候选（最快的用法）
python tools/strings.py 文件 -e all -t       # 扫全部编码 + 显示偏移
python tools/strings.py 文件 -a              # 全都看，不过滤
```

| 参数 | 作用 |
|---|---|
| `-f` | 只看 flag 候选 |
| `-e ascii\|utf16le\|utf16be\|all` | 扫描编码，**扫 exe 用 `all`** |
| `-t` | 显示十六进制偏移量 |
| `-n 6` | 最小字符串长度（默认 4） |
| `-a` | 全部显示，不隐藏噪音 |

输出按可靠性分级：`FLAG`（命中 `flag{...}` 格式，最可靠）> `BOILER`（编译器/系统样板串，靠名单）> `TEXT` > `WORD` / `NOISE`（启发式）。

### `carve.py` —— 找嵌套文件

```bash
python tools/carve.py 文件              # 只列出发现了什么
python tools/carve.py 文件 -x           # 抠出来存成 原文件名.偏移.后缀
python tools/carve.py 文件 -x -o 目录   # 抠到指定目录
```

原理是搜其他格式的魔数（`PK` / `Rar!` / `MZ` / `PNG` …）。像 `BM`、`MZ` 这种超短魔数在随机数据里极易撞车，所以额外做了结构校验——`MZ` 必须能找到合法 PE 头，`BM` 必须有合理的长度字段——避免大量假警。

### `lsb.py` —— 挖像素里的秘密

```bash
python tools/lsb.py 图片                                        # 自动模式：暴力试组合
python tools/lsb.py 图片 -c rgb -b 1 -o msb --dump > out.bin    # 指定组合导出原始字节
```

- 自动模式会遍历通道顺序 × 1~2 位 × 两种位序的组合；
- 判据：payload 一定从第 0 个像素开始，所以**正确组合的开头会是一长串干净的可读字符**；
- ⚠️ 只对 PNG / BMP 这类无损格式有效，JPEG 的压缩会破坏最低位。

### `unpack.py` —— 在内存里解开压缩包

```bash
python tools/unpack.py samples/nested2.png   # 直接传拼在图片后面的 ZIP 也行
```

专门用来补上"抠出来之后还得解压"这一步。设计上有两条硬约束：

| 风险 | 做法 |
|---|---|
| **Zip Slip**：包内条目写成 `../../evil.txt`，解压时写到目录外 | **完全不落盘**，只在内存里读，名字只用于显示；可疑路径额外标记 |
| **Zip 炸弹**：几十 KB 的包解出几十 GB | 单文件 2 MB、合计 8 MB、最多 200 条上限；用 `read(上限+1)` 边读边计数，**不相信 ZIP 头里报的大小** |

"里面没有 ZIP" 返回退出码 0 并打印一句说明——**没有找到东西是结论，不是故障**，不该让调用方以为出错了。

---

## 图片隐写的分层处理

```
拿到一张图
 ├─ triage 判类型
 ├─ strings 有东西？ → 第 1/2 层（尾部明文或 tEXt 块）
 ├─ carve 有魔数？   → 第 1 层（嵌套文件）→ unpack 展开（ZIP）
 └─ 都没有，图正常   → 第 3/4 层：lsb.py / 查宽高 / 看图本身
```

| 层 | 藏法 | 对应工具 | 状态 |
|---|---|---|---|
| 1 | 尾部追加明文 | `strings` | ✅ |
| 1 | 嵌套 ZIP | `carve` + `unpack` | ✅ |
| 1 | 嵌套 rar / 7z | `carve`（只能定位） | ❌ 缺解包 |
| 2 | PNG tEXt 块 / EXIF | `strings`（部分） | ⚠️ 待补 |
| 3 | LSB | `lsb.py` | ✅ |
| 3 | 通道分离 / 调色板 | — | ❌ 缺 |
| 4 | 改宽高 / 二维码 / 对比度 | — | ❌ 缺 |

---

## 练习题

所有题目都由脚本生成，flag 在脚本里写死，可以改。生成后拿 `tools/` 里的工具去解，等于一套自带答案的回归测试。

```bash
python practice/gen.py            # 编码题
python practice/gen_misc.py       # 尾部追加
python practice/gen_nested.py     # 嵌套压缩包
python practice/gen_lsb.py        # LSB 隐写
python practice/sqli_lab.py       # 起一个本地 SQL 注入靶场
```

---

## 评测：工具层到底行不行

"输出看起来干净多了"不是结论，"10 道解出 10 道、误报 1 条"才是。`practice/eval.py` 会现场生成一批**flag 已知**的样本，跑遍全部工具，再跟答案比对：

```bash
python practice/eval.py           # 默认跑完删样本
python practice/eval.py --keep    # 保留 samples/eval/ 方便手工复查
```

当前基线（每类 3 道，共 10 道，含 1 道双 flag 诱饵题）：

```
样本               期望由      实际解出           误报                         结论
----------------------------------------------------------------------
eval/lsb_1.png   lsb      lsb            —                          解出
eval/lsb_2.png   lsb      lsb            —                          解出
eval/lsb_3.png   lsb      lsb            —                          解出
eval/nested_1.png unpack   unpack         —                          解出
eval/nested_2.png unpack   unpack         —                          解出
eval/nested_3.png unpack   unpack         —                          解出
eval/exezip_1.exe unpack   unpack         —                          解出
eval/exezip_2.exe unpack   unpack         —                          解出
eval/exezip_3.exe unpack   unpack         —                          解出
eval/misc.png    strings  triage,strings flag{haha_this_is_a_decoy} 解出

解出 10/10　·　由期望的工具解出 10/10　·　换工具才解出 0　·　有误报的样本 1
总耗时 5.7s
```

四件值得看的事：

1. **`nested` 这一类最早是 0/3。** `carve` 明明找到了 ZIP 的位置，但没有任何工具会解压，链条断在中间——加了 `unpack.py` 之后才变成 3/3。**评测的价值就是让"看起来没问题"变成"确实有问题"。**
2. **`misc` 那道有诱饵。** 图片尾部追加了两段明文，一段是假 flag 一段是真的，工具如实报告了两条。真实比赛只有一次提交机会，**报出来的第一个不一定是对的**。
3. **误报数是给调参用的护栏。** 压缩噪音的时候，得盯着这个数字别把真 flag 一起压掉。
4. **`exezip` 是专门为"打规则的脸"造的**：一个 PE 文件屁股后面贴一整个 deflate 压缩的 ZIP。`strings` 扫不到明文，`unpack` 却能解——因为 ZIP 把索引放在文件末尾，前面多贴一段数据它照样能定位。这一类在"全跑"下解得出，在"自动调度"下规则版会漏，见下一节。

---

## 自动调度：规则 vs 模型

`--auto` 会在上面那遍之后再跑一轮**自动调度对照**：同一批样本，一次用规则调度，一次用模型（DeepSeek）调度，看谁解得快、谁解得准。

```bash
python practice/eval.py --auto     # 需要 .env 里有 DEEPSEEK_API_KEY，会花十几次 API 调用
```

模型回退**不会静默**：每次回退会把文件类型、已跑工具、回退原因和模型原始输出（截断 1000 字）追加到 `data/logs/agent_failures.jsonl`，超过 2MB 自动轮转。查看最近 10 条：

```bash
python server/demo_agent.py --failures
```

### 第一轮：规则只会"按类型走常规顺序"

（2026-11-11，`deepseek-flash`）

```
样本          期望由   规则版                                  模型版
lsb_1.png     lsb      解出 strings→carve→unpack→lsb 5步 1.0s  解出 strings→carve→lsb 4步 5.4s
lsb_2.png     lsb      解出 strings→carve→unpack→lsb 5步 1.0s  解出 strings→carve→lsb 4步 5.2s
lsb_3.png     lsb      解出 strings→carve→unpack→lsb 5步 1.0s  解出 strings→carve→lsb 4步 5.5s
nested_1.png  unpack   解出 strings→carve→unpack 4步 0.2s      解出 carve→unpack 3步 4.8s
nested_2.png  unpack   解出 strings→carve→unpack 4步 0.2s      解出 strings→carve→unpack 4步 7.5s
nested_3.png  unpack   解出 strings→carve→unpack 4步 0.2s      解出 strings→carve→lsb→unpack 5步 8.3s
exezip_1.exe  unpack   未解出 strings 2步 0.1s                 解出 strings→carve→unpack 4步 5.8s
exezip_2.exe  unpack   未解出 strings 2步 0.1s                 解出 strings→carve→unpack 4步 5.4s
exezip_3.exe  unpack   未解出 strings 2步 0.1s                 解出 strings→carve→unpack 4步 5.8s
misc.png      strings  解出 （直接收工） 1步 0.0s              解出 strings→carve 3步 7.9s

解出数：规则 7/10　模型 10/10
总步数：规则 34　模型 39
```

（一步 = 一次调度决定，含最后那次"收工"。triage 两种模式下都会先跑，序列从第一次调度决定开始。）

**模型第一次买到了准确率，而且只买在那三道 `exezip` 上。** 规则版的 `PLAN` 对"Windows 程序"只安排了 `strings`，跑完没看到 flag 就收工——它不知道"摘要里有嵌套文件"意味着还有下文。模型的输入里能看到 `embedded: 1`，于是去 `carve → unpack` 挖了出来。**规则先验的失败方式是安静的：它不报错，它只是自信地停下。**

### 第二轮：把模型的发现写回规则

模型最有价值的产出不是那三个 flag，而是**"规则漏了什么"的证据**。于是 `rules_decide()` 加了一条：

```python
embedded = (tried.get("triage") or {}).get("embedded") or []
if embedded and "unpack" in available and "unpack" not in tried:
    return {"tool": "unpack", "reason": "triage 报了 N 处嵌套文件，先展开看内容", ...}
```

同样的样本重跑（下表只摘三行，汇总按全部 10 道算）：

```
样本          期望由   规则版                      模型版
nested_1.png  unpack   解出 unpack 2步 0.1s        解出 strings→carve→unpack 4步 7.3s
exezip_1.exe  unpack   解出 unpack 2步 0.1s        解出 strings→carve→unpack 4步 5.3s
misc.png      strings  解出 （直接收工） 1步 0.0s   解出 lsb→strings 3步 6.3s

解出数：规则 10/10　模型 10/10
总步数：规则 28　模型 37
```

**规则追平了准确率，而且只用了 28 步、约 3.6 秒。** 模型 37 步、约 53 秒。这轮里模型没有一分准确率优势，还在 `misc` 上多跑了两步。

### 第三轮：原生 Function Calling + 规则快通道

前两轮的"模型版"靠提示词约束它输出 JSON。这一轮改用 API 原生的 `tools` / `tool_calls`，并加了一个 `hybrid` 模式：**高置信度规则信号直接走规则，其余交给模型。**

```bash
python practice/eval.py --auto --mode hybrid   # 也可以 --mode fc / json
```

（2026-12-09，`deepseek-flash`）

```
样本          期望由   规则版                                  模型版(hybrid)
lsb_1.png     lsb      解出 strings→carve→unpack→lsb 5步 1.0s  解出 strings→lsb 3步 3.7s
lsb_2.png     lsb      解出 strings→carve→unpack→lsb 5步 1.0s  解出 strings→lsb 3步 3.1s
lsb_3.png     lsb      解出 strings→carve→unpack→lsb 5步 1.0s  解出 strings→lsb 3步 3.7s
nested_1.png  unpack   解出 unpack 2步 0.1s                    解出 unpack 2步 0.1s
nested_2.png  unpack   解出 unpack 2步 0.1s                    解出 unpack 2步 0.1s
nested_3.png  unpack   解出 unpack 2步 0.1s                    解出 unpack 2步 0.1s
exezip_1.exe  unpack   解出 unpack 2步 0.1s                    解出 unpack 2步 0.1s
exezip_2.exe  unpack   解出 unpack 2步 0.1s                    解出 unpack 2步 0.1s
exezip_3.exe  unpack   解出 unpack 2步 0.1s                    解出 unpack 2步 0.1s
misc.png      strings  解出 （直接收工） 1步 0.0s              解出 （直接收工） 1步 0.0s

解出数：规则 10/10　模型(hybrid) 10/10
总步数：规则 28　模型 22
模型决策延迟：p50 0ms　p95 1515ms
```

同一天同一批样本，纯 `fc` 是 9/10、31 步，漏掉了 `nested_1`；`hybrid` 是 10/10、22 步。

**这一轮得到的四件事：**

1. **原生 function calling 先解决"格式可靠性"**：不用再从自由文本里抠 JSON，`tool_calls` 是结构化返回，解析失败率明显下降。
2. **但模型仍会忽略显式线索**：`nested_1` 的摘要里明明有 `embedded: 1`，它还是先跑 strings/carve/lsb。**高置信度规则要放在模型前面，不是后面。**
3. **快通道不是降级**：hybrid 里 7/10 的样本没调用模型（0ms），只有 LSB 这类"规则顺序笨、模型更会省步骤"的交给它；总步数反而从 28 降到 22。
4. **延迟要分开记**：决定耗时和工具执行耗时是两回事，p50/p95 比"总时长"更能说明模型花在哪。

### 第四轮：四组调度策略 + 检索质量

```bash
python practice/eval.py --compare    # 四组调度汇总
python practice/eval_rag.py -k 3     # 检索 recall@k / MRR
```

（2026-12-10，`deepseek-flash`，同一批 10 道样本）

```
策略           解出        总步数      决策p50     决策p95     RAG命中
rules        10/10      28         0         0          —
fc           10/10      30         2139ms    3655ms     —
hybrid       10/10      21         0         1373ms     —
hybrid+self  10/10      34         1207ms    2059ms     30
```

检索质量（15 条标注问题）：

```
平均 recall@3 = 0.900    recall@5 = 0.933    MRR = 0.933
```

**这一轮最诚实的结论：在这批样本上，Self-RAG 是纯开销。**

1. **四组都 10/10**：这批样本的题型（LSB / 嵌套 / exe+zip）已经被前面的规则写回完全覆盖，模型和检索都没有发挥空间。这恰恰说明"规则先验覆盖不到时模型才有用"——当规则覆盖了，模型就多余。
2. **hybrid 步数最少（21）**：规则快通道拦掉高置信度信号，只把 LSB 类交给模型，省了 7 步（比纯规则 28）。
3. **hybrid+self 反而 34 步**：检索到的参考资料有时让模型多绕几步；`AGENT_RAG=self` 还多付一次打分调用。Self-RAG 的收益是**条件性**的——只在"模型不确定、需要查资料"时为正，在规则已经覆盖的样本上是负的。
4. **这批样本测不出 Self-RAG 的价值**，因为它的价值在规则覆盖不到的样本上。要证伪或证实 Self-RAG，需要构造"未知类型、需要领域知识"的样本——这是下一批 eval 样本该补的缺口。

**教训**：评测不能只报对自己有利的数字。四组全满分时，比"谁更快"更有用的是"哪一组在什么条件下才是对的"。

### 第五轮：诱饵样本——规则会提前收工

新增 2 道「诱饵」样本：PNG 的 tEXt 里放一个假 flag，真 flag 藏在像素最低位。`triage` / `strings` 会先扫到假 flag。

**修复前（12 道样本）**

```
策略           解出        总步数
rules        10/12      30
fc           12/12      44
hybrid       10/12      23
hybrid+self  11/12      40
```

规则和 hybrid 都栽在诱饵上：`rules_decide` / `high_conf_rule` 里写的是"看到任何 flag 就停"，`triage` 扫到 tEXt 里的假 flag 直接收工，`lsb` 根本没跑。纯 FC 能解，是因为模型会继续试。

**修复：区分"候选"和"确认"**

```python
CANDIDATE_TOOLS = {"triage", "strings"}   # 这两个报的只是候选
# lsb / unpack / carve 报的才算确认
```

规则和 hybrid 都改成"只有确认的 flag 才收工"；提示词也同步加了「triage/strings 的可能是诱饵」。

**修复后（12 道样本）**

```
策略           解出        总步数
rules        12/12      42
fc           12/12      38
hybrid       12/12      28
hybrid+self  12/12      43
```

**代价**：非诱饵样本会多跑几步（`misc` 从 1 步变 5 步），换来对诱饵的鲁棒性。这正是"规则先验"和"鲁棒性"之间的取舍——没有免费的午餐，只有把代价写清楚。

### 这组实验里能带走的五件事

1. **规则先验覆盖不到的题型，模型能补上；补上之后就该写回规则。** 用模型的原因不是"它更聪明"，而是**它能看见规则看不见的线索**（摘要里的 `embedded`）。这条发现一旦变成代码，模型在这类题上就没有存在必要了。
2. **模型不是处处更聪明**：`misc` 那道 triage 已经把 flag 摆在摘要里了，它还是先跑了两个工具才停（两轮实测都是 3 步）。"已经挖到 flag 就立刻停"写在 prompt 第一条，它仍然不是每次都遵守。
3. **`temperature: 0` 不等于确定**：三张 lsb 样本交给模型的摘要完全相同（类型、已跑步数、工具清单全都一样），不同跑次里它有时直接选 lsb、有时先跑 strings。**几次跑之间一两步的差异是噪声，不能当成 prompt 改动的效果。**
4. **模型挂了会回落到规则**：有一轮模型连续两步没输出合法 JSON，调度自动切回规则（表里标"回退N"）。这是 `agent.py` 里 `decide()` 的分层，不是兜底口号。
5. **单轮、10 道样本，分辨率有限。** 模型版自己的波动就有 ±2 步，别拿一次跑的数字下强结论。

**结论**：这组评测能回答的不是"要不要模型"，而是"模型该放在哪"——**放在规则跑完、结果还说不清的时候，让它看摘要补判断；它的产出应该回流成规则，而不是长期占着调度位。** 第三轮把这个结论落成了代码：`hybrid` 让规则快通道先拦两种高置信度信号，模型只处理剩下的 3 道 LSB——准确率不掉，步数还少 6 步。

---

## 知识库检索（RAG）

`knowledge/` 放工具用法、题型套路、失败模式；`server/rag.py` 负责切分、向量化和检索。

- **切分**：按 Markdown 标题切段；长段 500 字滑窗，80 字重叠
- **向量**：TF-IDF（ASCII 词 + 中文字符二元组），L2 归一化
- **索引**：FAISS `IndexFlatIP`，落在 `data/rag/`（gitignore，可重建）
- **自动重建**：知识库文件的 mtime/大小指纹变了就重建

```bash
pip install faiss-cpu
cd server
python rag.py --build                     # 建索引
python rag.py "exe 后面藏了 zip 怎么找"    # 检索
python rag.py "LSB 隐写怎么解" -k 3
```

接入调度器（检索结果作为 `参考资料` 塞进模型输入）：

```bash
set AGENT_RAG=1        # 基础检索：查一次，直接塞给模型
set AGENT_RAG=self     # Self-RAG：检索 → 打分 → 不够就重写再查
python demo_agent.py ..\samples\lsb1.png
```

**Self-RAG 模式**（`AGENT_RAG=self`）：

1. 检索 top-3
2. 模型逐条判断相关性，过滤掉不相关的
3. 全被过滤 → 改写 query 再检索一次（最多 1 次）
4. **词面 top-1 永远保留**——实测打分模型会把最相关的“什么时候跑”判掉，不能让它删掉唯一强线索

**惰性触发**：检索只在“确实要问模型”时发生。`nested2` 走规则快通道，RAG 延迟是 0；`lsb1` 需要模型决策，才付约 1.9s 的打分开销。

实测（2026-12-09，`deepseek-flash`）：

- 检索本身 3–5ms；首次进程内加载索引约 190ms
- `lsb1.png`：基础检索 3.9s 解出；Self-RAG 约 7.5s（多一次打分调用），3 条参考全部保留
- `nested2.png`：规则快通道 0.1s 解出，RAG 0ms

**为什么先用 TF-IDF 而不是 BGE/API embedding**：离线、零模型下载、CTF 文档关键词密集，先拿到可跑的基线。接口已经留好，把 `vectorize_query` 换成 BGE-M3 或 API embedding 就能升级成语义检索；下一步才是 Self-RAG（检索前判断要不要查、检索后给文档打分、不够就重写查询）。

## 安全边界

这个项目的定位是**安全可控**，不是"给模型一个 shell 随便跑"。

| 边界 | 做法 |
|---|---|
| 工具白名单 | 只能调 5 个注册工具，模型不能执行任意命令 |
| 命令注入 | 子进程用参数数组调用，只传文件路径，不拼接命令字符串 |
| 超时 | 每个工具 60s 上限；超时返回退出码 124 + 错误信息，不抛 500 |
| 输出体积 | 单工具输出截断到 2MB，防止大文件把内存/前端打穿 |
| 上传体积 | 50MB 上限：`Content-Length` 先拦一道，读取时再兜底（只多读 1 字节判断超限） |
| 写盘副作用 | `carve` 只列不解、`unpack` 在内存展开，工具默认不往磁盘写文件 |
| 事件循环 | `/api/analyze` 是同步端点，FastAPI 放进线程池，子进程不阻塞事件循环 |
| 失败留痕 | 模型回退写 `data/logs/agent_failures.jsonl`，但不记录完整文件路径 |

还没做的：身份认证、限流、Docker 沙箱。本地 demo 够用，公网部署前要补。

## 已知局限

- `carve.py` 只做魔数匹配 + 少量结构校验，不是完整的文件系统解析器，遇到分片存储/加密容器无能为力；
- `unpack.py` 只认 ZIP，rar / 7z / tar 不支持（加它们要引外部依赖，暂缓）；
- `lsb.py` 的自动模式只覆盖逐位读取这一种模型，不处理调色板索引、通道间插值、位平面切分等变体；
- `strings.py` 的 tEXt / EXIF 提取是顺带做的，不完整，正式场景请用 `exiftool`；
- `server/toolbox.py` 靠**正则解析工具的标准输出**拿到结构化数据——工具改了输出格式，解析器就会静默失效。这是"工具是黑盒程序"这个设计的代价，缓解办法是 `practice/eval.py` 这条回归测试线。

### 还没做的

- 后端解压只落在内存里，**不提供"下载抠出来的文件"**——要做就得引入临时文件生命周期管理；
- 页面上的"该跑哪个工具"仍然由人勾选，没有自动调度（这是有意保留的：先有可靠的工具层，再接模型）。

---

## 说明

- 工具与笔记均为个人学习用途。`practice/portswigger_sqli_solutions.md` 是对 [PortSwigger Web Security Academy](https://portswigger.net/web-security) 官方靶场的个人解题笔记，靶场本身版权归 PortSwigger 所有。
- 请仅在**获得授权**的目标上使用这些工具（CTF 靶场、自己的实验环境、有书面授权的渗透测试）。

## License

MIT
