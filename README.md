# BookAgent · 智能图书整理助手（智能体版）

参考 **EduAgent**（Vue 3 SPA + FastAPI + Orchestrator + LangGraph Agent + MCP 工具 + SSE 流式推送）架构实现的本地图书分类智能体：

> 扫描本地目录中的电子书 → 到豆瓣读书匹配图书与标签 → 确定分类 →
> 在根目录下创建类别目录 → **单分类移动到对应目录；多个标签分类则复制到每个类别目录**。
> 执行前生成整理计划并等待人工确认（HitL），执行后产出整理报告，可继续用自然语言追问。

本项目的文件操作与豆瓣分类逻辑复用了同目录下的 CLI 版引擎项目 [`book-organizer`](../book-organizer)（`book_organizer` 包），在其之上构建了多 Agent、Web UI、会话/报告持久化、流式进度与人工确认等工作流能力。

---

## ✨ 功能特性

- **双 Agent 协作（LangGraph StateGraph）**
  - **图书整理 Agent（organizer）**：`加载上下文 → 扫描目录 → 豆瓣分类 → 评估计划 → 生成计划 → 人工确认(interrupt) → 执行 → 生成报告 → 保存报告/记忆`
  - **图书问答 Agent（librarian）**：`加载上下文 → 问题分类 → 检索报告 → 生成回答（流式 token）→ 保存记忆`，支持汇总、分类目录、未匹配、逐本明细、分类原因、历史报告、结构化解读等
- **Orchestrator 意图路由**：规则路由 + 预过滤（问候/能力咨询）+ 澄清（缺少目录）+ 流水线（`整理并解读`：先整理，再由问答 Agent 解读报告）；可选 LLM 增强（未配置时完全离线规则运行）
- **统一类别分类机制（`backend/classification/`）**
  - **一套统一类别表（闭集）**：中图分类号（CLC 前缀表，多候选）、原版 BISAC/ONIX、百度百科信息框（只采信“类别/题材/分类/中图分类号”字段）、豆瓣常用标签同义词与书城分类（预留）全部映射到同一类别表（哲学、宗教、历史、传记、文学、小说、科幻、管理、商业、科技、语录 等 34 类）
  - **双模式**：离线时仅用规则与离线来源（豆瓣标签/ISBN 匹配），保持旧版行为；LLM 增强开启时走完整流程：LLM 初判（不联网，选 5 个候选）→ 分阶段检索（阶段 0 ISBN 精确匹配 → 阶段 1 豆瓣/百科/书城并发 → 阶段 2 译作或证据不足时用豆瓣“原作名”/ISBN 查原版 BISAC）→ 规则层 → LLM 标签归一与证据裁决 → 融合打分取 top-3
  - **证据权重**：`站点权重 × 字段类型权重 × 匹配强度`（ISBN 精确 1.0 / 书名+作者 0.9 / 仅书名模糊 0.6），来源包含中图分类号、原版 BISAC、百度百科信息框、豆瓣标签、书城分类、豆瓣短评、LLM 推断
  - **规则层**：书名副标题模式（传/评传/自传/回忆录/年谱 → 传记；语录/箴言/名言/“XX的话” → 语录）、责任方式（编著/汇编削弱传记、增强语录）、硬约束（中图 F/T/B 且独立传记证据 < 2 条时传记不得排第一）、高权重来源一致性奖励（×1.2）
  - **LLM 裁决与复核**：闭集打分 JSON（每类必须附证据），不确定性高或 top2 差距 < 0.1 时换提示词复核投票；每次结果都带完整证据链
  - **融合输出**：融合分 ≥ 0.35 且 ≥ top×0.4 的类别最多保留 3 个；最高分 < 0.5 或 top2 接近且证据冲突时标记“低置信”，计划/明细中会提示人工复核；按 ISBN 或 书名+作者 缓存结果
- **HitL 人工确认**：整理前先展示逐本计划与目标路径，确认后才修改文件；取消不改动任何文件；待确认计划在会话中可恢复（LangGraph Checkpointer + `interrupt` / `Command(resume=...)`）
- **MCP 工具服务**：`douban`（search_books / get_book_tags / lookup_isbn）与 `files`（resolve_directory / scan_books / plan_book / execute_book），同时以 JSON-RPC 2.0 HTTP 端点暴露
- **SSE 流式协议**：路由决策、进度、逐本分析、计划、中断确认、执行结果、token、报告、元信息、错误、结束事件
- **本地持久化（SQLite）**：用户、会话与消息、会话记忆、整理报告（`data/book_agent.db` + `data/reports/*.json`）
- **Vue 3 前端**：登录页、工作台仪表盘、智能问答（流式对话 + 计划确认 + 报告卡片）、目录整理表单、整理报告列表/详情、历史会话、使用指南；深海军蓝侧边栏 + 蓝色主视觉风格
- **认证**：标准库实现 HMAC-SHA256 JWT + PBKDF2 密码哈希；可一键关闭登录（本地模式）
- **测试**：基于标准库 `unittest` 的 84 个后端测试（MCP、路由、Organizer、Librarian、统一分类机制、HTTP API 全链路）

---

## 🏗 架构

```
Vue 3 SPA (frontend/dist)
   │  fetch + SSE (text/event-stream) / JWT Bearer
   ▼
FastAPI (backend/main.py)
   ├── /api/v1/auth        登录 / 当前用户
   ├── /api/v1/chat        统一对话 SSE、确认/取消、待确认查询
   ├── /api/v1/organize    结构化整理 SSE
   ├── /api/v1/sessions    会话列表 / 详情 / 重命名 / 删除
   ├── /api/v1/reports     报告列表 / 详情
   ├── /api/v1/dashboard   统计 / Agent / MCP 信息
   ├── /mcp                MCP JSON-RPC 2.0（/mcp/files、/mcp/douban）
   ▼
Orchestrator（路由 / 预过滤 / 选项提取 / 流水线）
   ├── Organizer Graph (LangGraph + interrupt/Command + InMemorySaver)
   ├── Librarian Graph (LangGraph + InMemorySaver)
   ▼
MCP Tool Layer（ToolRegistry / McpToolClient / McpDoubanClient）
   ├── douban server ──► book_organizer.douban.DoubanClient（豆瓣网 + 本地缓存）
   └── files server  ──► book_organizer.organizer.Organizer / scanner（移动/复制/冲突）
   ▼
SQLite（users / sessions / messages / reports）+ data/reports/*.json
```

### 目录结构

```
book-organizer-agent/
├── backend/
│   ├── main.py                  FastAPI 入口、生命周期、SPA 静态资源回退
│   ├── config.py                环境变量配置、.env 加载、引擎路径定位
│   ├── auth/security.py         PBKDF2 密码哈希、HMAC-SHA256 JWT
│   ├── core/
│   │   ├── orchestrator.py      路由、预过滤、选项提取、SSE 编排、流水线、确认恢复
│   │   ├── memory.py            LangGraph Checkpointer（按 Agent 隔离线程记忆）
│   │   ├── llm_factory.py       可选 LLM（OpenAI 兼容，如 DeepSeek；支持复核模型）
│   │   ├── retry.py             异步重试工具
│   │   ├── exceptions.py        业务异常
│   │   └── logger.py            日志配置
│   ├── classification/          统一类别分类机制
│   │   ├── taxonomy.py          统一类别表 + CLC / BISAC / 标签 / 百科映射
│   │   ├── models.py            来源权重表、证据/裁决/融合结果模型
│   │   ├── providers.py         豆瓣 / 百度百科 / 原版 BISAC 证据检索（超时降级）
│   │   ├── rules.py             标题模式、责任方式、硬约束、一致性奖励、短评信号
│   │   ├── llm_judge.py         LLM 初判、标签归一（缓存）、裁决、复核投票
│   │   ├── fusion.py            融合打分、top-3 筛选、低置信判定、证据链
│   │   └── pipeline.py          分阶段检索编排、提前停止、结果缓存
│   ├── mcp/
│   │   ├── registry.py          MCP 风格工具注册表 + JSON-RPC 2.0 协议
│   │   ├── client.py            McpToolClient / McpDoubanClient 适配器
│   │   ├── douban_server.py     豆瓣工具服务（缓存、延迟、重试）
│   │   └── file_server.py       文件计划/执行工具（路径安全校验）
│   ├── agents/
│   │   ├── organizer/           整理 Agent：state / options / nodes / graph
│   │   └── librarian/           问答 Agent：state / nodes / graph
│   ├── db/store.py              SQLite 存储：用户、会话、消息、报告、统计
│   └── api/
│       ├── deps.py              当前用户依赖（JWT 或本地用户）
│       ├── router.py            聚合 /api/v1 路由
│       └── v1/                  auth / chat / organize / sessions / reports / dashboard / meta / mcp / sse
├── frontend/
│   ├── src/                     Vue 3 + Vite SPA（views / components / composables / utils）
│   ├── vite.config.js           /api、/mcp 开发代理，构建输出 dist/
│   └── dist/                    构建产物（后端自动托管）
├── tests/                       unittest 测试（84 项）
├── requirements.txt
├── .env.example
├── run.py                       便捷启动入口
└── README.md
```

---

## 🚀 快速开始

### 1. 环境要求

- Python 3.10+（已在 Python 3.11 验证）
- Node.js 18+（已在 Node 22 验证，仅前端构建需要）
- 同级目录存在 CLI 版引擎项目 `book-organizer`（或通过 `BOOK_ORGANIZER_PATH` 指定，或复制到 `vendor/book-organizer`）

### 2. 安装后端依赖

> 请使用 Python 3.10+ 的解释器安装并启动（项目依赖 `langgraph>=1.0`）。
> 注意：Anaconda 默认的 `base` 环境为 Python 3.8，不可用；请使用已建好的 `EduAgent` 环境（Python 3.11）或新建一个 3.11 环境。
> 安装与启动必须使用**同一个** Python。

```bash
# 方式 A：使用已有的 EduAgent 环境（示例路径）
"C:/ProgramData/Anaconda3/envs/EduAgent/python.exe" -m pip install -r requirements.txt

# 方式 B：新建 conda 环境
conda create -n book-agent python=3.11 -y
conda activate book-agent
pip install -r requirements.txt

# 安装后的启动命令（任选其一，确保使用上面安装依赖的解释器）
#   python -m backend.main
#   python run.py
#   uvicorn backend.main:app --host 127.0.0.1 --port 8731


### 3. 构建前端（已构建可跳过）

```bash
cd frontend
npm install
npm run build        # 生成 frontend/dist，由后端自动托管
```

> 开发联调可使用 `npm run dev`（默认 http://localhost:5173，已代理 `/api` 与 `/mcp` 到 127.0.0.1:8731）。

### 4. 启动

```bash
cd book-organizer-agent
python -m backend.main
# 或 python run.py
# 或 uvicorn backend.main:app --host 127.0.0.1 --port 8731
```

浏览器访问 **http://127.0.0.1:8731**（若未构建前端会返回构建提示；API 文档见 http://127.0.0.1:8731/docs）。

### 5. 演示账号

| 用户名 | 密码 | 显示名 | 角色 |
| --- | --- | --- | --- |
| `student01` | `123456` | 同学 | user |
| `admin` | `admin123` | 管理员 | admin |

也可设置 `BOOK_AGENT_AUTH_ENABLED=0` 关闭登录（所有请求使用本地用户 `local`）。

---

## 🧑‍💻 使用方式

### 方式一：智能问答（自然语言）

进入「智能问答」页面（或直接调用 `/api/v1/chat/stream`），发送示例：

```text
整理 "D:\My Books"
整理 D:\Books 最多2个分类 保留源文件 未匹配的放到未分类 跳过冲突
整理 D:\Books 并解读
```

- 默认先输出逐本整理计划，界面显示计划卡片与「确认执行 / 取消」按钮；
- 点击「确认执行」调用 `/api/v1/chat/confirm` 恢复 LangGraph 中断并执行文件操作；
- 「整理并解读」走流水线：自动执行后由问答 Agent 生成结构化解读。

整理完成后可在同一会话继续提问：

```text
刚才整理了多少本？
有哪些分类目录？
哪些书没有匹配到分类？
为什么《活着》分到这些分类？
列出每本书的明细
查看历史报告
解读一下本次整理结果
```

### 方式二：目录整理表单

「目录整理」页面填写目录路径与选项（最多分类数、标签策略、冲突处理、未匹配回退目录、保留源文件、直接执行），实时查看扫描/分类进度、逐本计划并确认执行。

### 方式三：整理报告

「整理报告」页面列出全部报告，详情页包含统计、逐本明细、分类目录分布、整理选项与 Markdown 原文；可点击「基于此报告提问」跳转到问答页针对该报告继续追问。

### 自然语言选项速查

| 说法示例 | 效果 |
| --- | --- |
| `最多2个分类` / `不限标签数量` | 每本书最多取用的分类标签数（默认 3；不限会使用所有可用分类标签） |
| `按标签顺序` / `按标签顺序取前2个` | 按豆瓣标签原始顺序取前 N 个（`strategy=top`），否则智能筛选 |
| `保留源文件` / `不删除源文件` / `只复制` | 多标签复制后不删除根目录源文件 |
| `未匹配的放到未分类` / `归入待分类` | 未匹配图书归入指定回退目录（目录名会做安全清洗） |
| `跳过冲突` / `覆盖同名文件` | 目标存在同名文件时的策略（默认 `rename`，生成 `文件名 (1).epub`） |
| `直接执行` / `不用确认` | 跳过人工确认，生成计划后自动执行 |
| `刷新缓存` / `不使用缓存` | 忽略豆瓣本地缓存重新查询 |
| `只处理pdf,epub` | 限定扫描的扩展名 |

> 说明：流水线「整理并解读」会自动执行（`auto_confirm=true`）；普通整理默认等待确认。

---

## 🔌 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 |
| POST | `/api/v1/auth/login` | 登录，返回 `access_token` 与用户信息 |
| GET | `/api/v1/auth/me` | 当前用户、是否开启鉴权、演示账号 |
| POST | `/api/v1/chat/stream` | 统一对话 SSE（路由 → organizer / librarian / pipeline / clarify / 预过滤） |
| POST | `/api/v1/chat/confirm` | 确认或取消挂起的整理计划（`action: confirm \| cancel`） |
| GET | `/api/v1/chat/pending/{session_id}` | 查询会话待确认的整理计划 |
| POST | `/api/v1/organize/stream` | 结构化整理 SSE（`directory` / `options` / `auto_confirm`） |
| GET/POST | `/api/v1/sessions` | 会话列表 / 新建会话 |
| GET/PATCH/DELETE | `/api/v1/sessions/{id}` | 会话详情（消息、待确认计划、最新报告）/ 重命名 / 删除 |
| GET | `/api/v1/reports` | 报告列表（`limit`、`session_id`） |
| GET | `/api/v1/reports/{id}` | 报告详情（完整 report + Markdown） |
| GET | `/api/v1/dashboard` | 统计、最近报告、Agent 与 MCP 信息 |
| GET | `/api/v1/meta` | 公共元信息（版本、鉴权、LLM、Agent、MCP、默认选项） |
| GET | `/mcp` | MCP 工具服务列表 |
| POST | `/mcp/{server}` | MCP JSON-RPC 2.0（`initialize` / `tools/list` / `tools/call`） |

除 `/api/health`、`/api/v1/meta`、`/api/v1/auth/login`、`/mcp/*` 外，接口在开启鉴权时均需 `Authorization: Bearer <token>`。

### SSE 事件

`routing_decision` · `progress` · `item` · `plan` · `interrupt` · `item_result` · `token` · `report` · `meta` · `error` · `done`

每个事件以 `data: {"type": "...", ...}\n\n` 推送；`done` 事件包含 `session_id`、`report_id`、`interrupted`。

### MCP 工具

| Server | 工具 |
| --- | --- |
| `douban` | `search_books(query)`、`get_book_tags(subject_id)`、`lookup_isbn(isbn)` |
| `files` | `resolve_directory(directory)`、`scan_books(directory, extensions?)`、`plan_book(...)`、`execute_book(...)` |

示例（PowerShell / curl 均可）：

```bash
curl -s -X POST http://127.0.0.1:8731/mcp/files \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'

curl -s -X POST http://127.0.0.1:8731/mcp/files \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"scan_books","arguments":{"directory":"D:\\Books"}}}'
```

---

## ⚙️ 环境变量

复制 `.env.example` 为 `.env`（或 `.env.local`）后修改；已存在的系统环境变量优先。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `BOOK_AGENT_ENV` | `local` | 运行环境标识 |
| `BOOK_AGENT_HOST` / `BOOK_AGENT_PORT` | `127.0.0.1` / `8731` | 监听地址与端口 |
| `BOOK_AGENT_DATA_DIR` | `./data` | SQLite 与报告 JSON 数据目录 |
| `BOOK_AGENT_AUTH_ENABLED` | `1` | `0` 关闭登录（本地用户 `local`） |
| `BOOK_AGENT_JWT_SECRET` | 开发默认值 | JWT 签名密钥（生产务必修改） |
| `BOOK_AGENT_TOKEN_TTL_HOURS` | `168` | 令牌有效期（小时） |
| `BOOK_AGENT_CACHE_FILE` | 数据目录下默认文件 | 豆瓣查询缓存路径 |
| `BOOK_AGENT_DELAY` | `1.5` | 豆瓣请求间隔（秒） |
| `BOOK_AGENT_TIMEOUT` | `15` | 豆瓣请求超时（秒） |
| `BOOK_AGENT_RETRIES` | `3` | 豆瓣请求重试次数 |
| `BOOK_AGENT_MAX_TAGS` | `3` | 默认最多分类标签数 |
| `BOOK_AGENT_MIN_SCORE` | `0.72` | 豆瓣匹配最低相似度 |
| `DEEPSEEK_API_KEY` | 空 | 配置后启用 LLM 增强；为空则纯规则模式 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容接口地址 |
| `BOOK_AGENT_LLM_MODEL` | `deepseek-chat` | LLM 模型名 |
| `BOOK_AGENT_LLM_ENABLED` | `1` | 配置 Key 后是否启用 LLM |
| `BOOK_AGENT_LLM_REVIEW_MODEL` | 空 | 复核投票使用的更强模型（留空与主模型相同） |
| `BOOK_AGENT_CLASSIFICATION_WEB` | `1` | LLM 增强开启时是否并发抓取百科/详情/短评/原版 BISAC 等联网证据 |
| `BOOK_AGENT_CLASSIFICATION_TIMEOUT` | `4` | 单个联网证据源超时（秒），超时按缺失处理 |
| `BOOK_ORGANIZER_PATH` | 自动查找 | CLI 版引擎 `book-organizer` 目录路径 |

---

## 🧪 测试

```bash
cd book-organizer-agent
python -m unittest discover -s tests -t . -v
```

测试使用标准库 `unittest`（异步用例通过 `IsolatedAsyncioTestCase`），覆盖：

- `tests/test_mcp.py`：工具注册、扫描/计划/执行、路径安全、JSON-RPC 协议、豆瓣客户端适配
- `tests/test_orchestrator.py`：目录与选项提取、预过滤、意图路由、澄清、流水线
- `tests/test_organizer_agent.py`：HitL 中断/确认/取消、多标签复制、单分类移动、未匹配与回退目录、保留源文件、冲突重命名/跳过、错误隔离、选项、报告与记忆落库
- `tests/test_librarian_agent.py`：汇总、分类目录、未匹配、分类原因、明细、历史、帮助、无报告场景、指定报告、记忆累积
- `tests/test_classification.py`：统一类别表映射（CLC/BISAC/标签）、规则层（标题/责任方式/硬约束/一致性奖励）、百科/豆瓣/BISAC 解析、LLM 初判/归一/裁决/复核解析、融合与低置信、《本质》《四大圣哲》两本校验书、缺源降级与缓存
- `tests/test_api.py`：JWT 登录与鉴权、SSE 整理/确认/流水线、会话 CRUD 与归属隔离、报告、仪表盘、预过滤、澄清、MCP HTTP 端点、关闭鉴权模式

所有测试使用临时数据目录与假豆瓣客户端，不会访问网络或污染真实数据。

---

## 📝 说明与常见问题

- **数据位置**：默认 `data/book_agent.db`（用户 / 会话 / 消息 / 报告）与 `data/reports/<report_id>.json`（报告文件）。删除 `data/` 可重置全部数据（演示账号会在启动时自动重建）。
- **豆瓣请求**：内置本地缓存、请求间隔与重试；单本图书查询失败不会中断整次整理，失败原因会写入报告明细，可在稍后重新整理。
- **多标签复制**：复制到每个类别目录成功后会删除根目录源文件；开启「保留源文件」则只复制不删除。若某个目标复制失败，会尽量回滚已复制的文件并保留源文件。
- **同名冲突**：默认自动重命名（`文件名 (1).epub`）；`skip` 会跳过该目标，`overwrite` 会覆盖目标文件。
- **并发 / 多 Worker**：LangGraph 记忆使用进程内 `InMemorySaver`，待确认计划保存在当前进程；请以单 Worker 方式运行（默认即单进程），持久化的会话与报告在 SQLite 中。
- **前端开发**：`frontend` 使用 Vue 3 + Vite，所有 API 通过相对路径 `/api/v1`、`/mcp` 访问；生产环境由 FastAPI 直接托管 `frontend/dist` 并支持 SPA 回退。
- **与 CLI 版关系**：分类策略、文件名解析、豆瓣客户端与文件计划/执行引擎均来自 `book-organizer`；本智能体版增加了编排、Agent 状态图、人工确认、流式推送、Web 界面、会话记忆与报告问答。
