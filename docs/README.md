# 任务中心（Task Center）— V2 独立子项目

> 位置：`projects/task-center/`（云匠矩阵 V2.0 仓库内）
> 版本：2.0.0 ｜ 状态：开发完成，待验收；验收通过后按 `docs/02-验收清单与接入方案.md` 接入 V2
> 边界：本项目的开发过程不修改 V2 任何现有文件，只**只读**导入 `_runtime/` 下的任务快照。

## 1. 目标与能力

把 V2 原先散落在 `_runtime/plan/tasks_export.json`、`deliveries/*/evidence.json` 与 wiki/dispatch 文档里的任务信息，收拢为一个有主线、有分级、有状态机、可实时上报、可树形展示的任务中心：

| 需求 | 实现 |
|---|---|
| 任务要有主线 | 四级树：**主线（mainline）→ 里程碑（milestone）→ 任务（task）→ 验收项（subtask/AC）**；提供 `ML-*` / `MS-*` / `T-*` 自动编号与依赖关系（`depends_on`，带防环校验） |
| 要有分级 | 两级维度：层级（主线/里程碑/任务/验收项）+ 优先级 **P0~P3**（附 SLA 小时数、截止时间） |
| 有状态管理 | 8 个状态 `todo / started / blocked / review / accepted / rejected / done / cancelled`；**唯一写入口** `POST /tasks/{id}/transition`，10 条显式迁移（动词 start/resume/rework/reopen/block/submit/accept/reject/merge/cancel），带角色约束、必填原因、验收项全完成门禁、终态不可流转；全部变化写入 append-only 事件流水（`seq` 全局自增） |
| 执行 AI 实时更新 | REST `POST /tasks/{id}/transition|progress|comment`、验收项 `POST /subtasks/{id}/complete`、心跳 `POST /agents/{id}/heartbeat`；看板侧 **SSE** `/api/v1/stream`（断线自动重连、6s 轮询兜底）；执行体侧 `taskctl` 命令行（标准库 urllib，零依赖） |
| 提供操作接口 | REST `/api/v1/*`（27 个端点）+ Swagger `/api/docs` + `taskctl` 命令行 + 前端「接口指南」页（可复制 curl/示例） |
| 树形结构显示 | Vue 3 + **Element Plus `el-tree`**（`node-key=uid` 虚拟滚动关闭，容器级展开/折叠，搜索与状态/执行体筛选前端实时重算统计） |
| Vue 选组件库 | **Element Plus 2.x**（见 §3 选型理由） |
| 作为 V2 的一个项目 | 独立目录 `projects/task-center/`，独立 SQLite（`data/taskcenter.db`），独立端口 8900；不依赖且不修改 V2 运行时 |

## 2. 目录结构

```
projects/task-center/
├─ backend/
│  ├─ taskcenter/
│  │  ├─ config.py    环境变量配置（DB/令牌/心跳 TTL/陈旧阈值/CORS）
│  │  ├─ domain.py    状态机、迁移表、角色权限、优先级、错误类型
│  │  ├─ db.py        SQLite（WAL、RLock、BEGIN IMMEDIATE）与 7 张表 DDL
│  │  ├─ broker.py    进程内 SSE 广播（asyncio.Queue，慢消费者丢最旧）
│  │  ├─ service.py   领域服务：唯一写入口，所有变更落事件并发布
│  │  ├─ importer.py  只读导入 V2 快照（tasks_export/roster/deliveries/evidence）
│  │  ├─ seed.py      默认执行体 W1/W2/W3/mavis-1~6/owner 与空库起步主线
│  │  ├─ schemas.py   Pydantic v2 请求体
│  │  ├─ app.py       FastAPI 路由、鉴权、SSE、静态托管、Swagger
│  │  └─ cli.py       taskctl 命令行客户端
│  └─ tests/          pytest（27 项：状态机 / API / 实时 / 导入器）
├─ web/               Vue 3 + TS + Vite + Pinia + Element Plus
│  ├─ src/views       TreeView / AgentsView / ApiGuideView
│  ├─ src/components  StatsBar / MainlineSidebar / TreeNode / TaskDrawer /
│  │                  ActionDialog / EntityDialog / TaskFormDialog / StateTag
│  ├─ src/stores/task.ts  状态、筛选、SSE/轮询、动作调用
│  └─ dist/           已构建的静态产物（由后端托管，单端口访问）
├─ scripts/start.py   启动脚本（后端 + 已构建前端，默认 127.0.0.1:8900）
├─ data/              taskcenter.db（SQLite，运行时生成，不入库）
└─ docs/              README、验收清单与接入方案
```

## 3. 技术栈与组件库选型

| 层 | 选型 | 理由 |
|---|---|---|
| 后端 | Python 3.12、FastAPI 0.138、uvicorn、Pydantic v2、标准库 sqlite3 | 与 V2 现有技术栈一致，环境已装，不引入新依赖；单文件 SQLite 便于单机/双机同步 |
| 实时 | SSE（`text/event-stream`）+ `EventSource` + 6s 轮询兜底 | 单向服务端推送足够看板场景；比 WebSocket 简单，穿透反向代理容易，断线重连带 `retry`/`Last-Event-ID` 语义 |
| 前端 | Vue 3.5 + TypeScript 5.7 + Vite 6 + Pinia 3 + vue-router 4 | 与 V2 `RS/unified_platform/web` 控制台同栈，团队无须第二套心智模型 |
| 组件库 | **Element Plus 2.14**（`@element-plus/icons-vue`、中文 locale、SCSS 主题变量定制主色 `#3451b2`） | ① 任务中心核心是树，`el-tree` 成熟支持懒展开、勾选、过滤、节点插槽，能直接承载“主线-里程碑-任务-验收项”四级异构节点自定义行；② 表格（`el-table`）、抽屉（`el-drawer`）、表单校验、对话框、时间线、消息提示等交付态组件齐全，可少写大量基础件；③ Vue 3 生态使用面最广、文档与中文资料最全，后续 V2 其他页面复用成本低；④ 支持按需/主题定制，不牺牲视觉一致性。备选 Naive UI 更轻但生态与团队熟悉度不及 Element Plus；Ant Design Vue 体量更大且无障碍细节一般，故未选 |

### 状态机（10 条迁移）

```
todo ──start──▶ started ──submit──▶ review ──accept──▶ accepted ──merge──▶ done
                  │  ▲                  │
           block  │  │ resume/rework    │ reject(需原因)
                  ▼  │                  ▼
               blocked / rejected ──rework──▶ started
accepted ──reopen(仅 owner)──▶ started
任意非终态 ──cancel(仅 owner，需原因)──▶ cancelled
终态：done / cancelled（不可再流转）
```

- `submit` 要求**全部验收项已完成**，否则 409 `subtasks_incomplete`（返回 `detail:{done,total}`）。
- `review/accepted/done/cancelled` 不可增删验收项；`blocked/rejected` 不可直接开工，须先走 `resume/rework`。
- 进度口径：有验收项时进度 = 完成数/总任务数（`/progress` 上报会返回 409 `progress_managed_by_subtasks`）；无验收项时由 `/progress` 上报；容器节点进度 = 子节点均值。

### 角色与鉴权

| 角色 | 身份 | 权限 |
|---|---|---|
| owner | `W1`、`owner` | 全部动作（含新建/取消/reopen/登记执行体） |
| reviewer | `W2` | 验收通过、退回、合入（accept/reject/merge）以及对根内容的管理 |
| executor | `W3`、`mavis-1~6` | 仅能对自己负责（`assignee`）的任务执行 start/resume/rework/block/submit、报进度/评论/验收项 |

写操作必须提供 `X-Actor` 请求头（或 `body.actor`）且该身份已登记；空库引导规则：表为空时允许 `W1`/`system` 登记首批执行体。配置 `TASK_CENTER_TOKEN` 后所有接口（除 `/api/v1/health`）需 `Authorization: Bearer <token>` 或 `X-Hub-Token`（SSE 因 EventSource 限制可用 `?token=`）。

## 4. 快速开始

> **生产部署（2026-12-26 起）**：服务运行在 W3 所在机器 **腾讯云 `tccloud`** 的 `C:/rhgc/task-center/`，由看护进程常驻（仅回环 `127.0.0.1:8900`），经 V2 公网网关 `/p/taskcenter/` 对外提供：`http://49.233.165.182:8000/p/taskcenter/`（或 `:8443`，需网关 Basic / 口令登录）。本机 TTT002 的 8900 开发实例已停；生产库为 `tccloud:C:/rhgc/task-center/data/taskcenter.db`。详见 `docs/03-W3部署与网关接入记录.md`。以下为本机开发/回退时使用的命令：

```bash
cd projects/task-center

# 1) 导入 V2 现有快照（默认重置重建 data/taskcenter.db；--no-reset 保留现有库）
PYTHONPATH=backend python -m taskcenter.importer

# 2) 启动（后端 + 已构建前端，单端口）
python scripts/start.py --port 8900
#    浏览器打开 http://127.0.0.1:8900/       任务树看板
#               http://127.0.0.1:8900/api/docs Swagger
#               http://127.0.0.1:8900/agents   执行体心跳与实时事件
#               http://127.0.0.1:8900/api-guide 接口指南

# 3) 前端开发模式（可选）
cd web && corepack pnpm install && corepack pnpm dev   # 5174 端口，/api 代理到 8900
corepack pnpm build && corepack pnpm typecheck
```

### 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `TASK_CENTER_DB` | `projects/task-center/data/taskcenter.db` | SQLite 路径 |
| `TASK_CENTER_TOKEN` | 空（免鉴权） | API 令牌 |
| `TASK_CENTER_HEARTBEAT_TTL` | `180` | 心跳在线 TTL（秒） |
| `TASK_CENTER_STALE_HOURS` | `4` | 进行中任务多久无进展判为 `stale` 风险 |
| `TASK_CENTER_REVIEW_AGING_HOURS` | `8` | 待验收多久判为 `review_aging` 风险 |
| `TASK_CENTER_CORS` | `http://127.0.0.1:5174,http://localhost:5174` | 允许的跨域来源 |
| `TASK_CENTER_PORT` / `TASK_CENTER_HOST` | `8900` / `127.0.0.1` | `scripts/start.py` 监听地址 |

### 执行 AI 的三种上报方式（任选其一，同一套接口）

1. **命令行 `taskctl`**（推荐给执行体脚本，零依赖）：
   ```bash
   export TASK_CENTER_URL=http://127.0.0.1:8900 TASK_CTL_ACTOR=mavis-1
   PYTHONPATH=backend python -m taskcenter.cli work --agent mavis-1   # 我的收件箱
   ... start T-001 ; ... ac-done T-001 --evidence "pytest 27 passed"
   ... submit T-001 ; ... heartbeat ; ... show T-001
   ```
2. **REST**：`curl -X POST .../api/v1/tasks/T-001/transition -H 'X-Actor: mavis-1' -H 'Content-Type: application/json' -d '{"to":"started","verb":"start"}'`
3. **Python（标准库 urllib/httpx 均可）**：见 `/api-guide` 页面示例，或直接读 `taskcenter/cli.py` 的 `_request`。

### 测试

```bash
cd projects/task-center/backend
python -m pytest -q --basetemp="../data/_pytest_tmp"   # 27 passed
```

## 5. 数据与导入

- 表：`meta / agents / mainlines / milestones / tasks / subtasks / events`，定义见 `backend/taskcenter/db.py`。
- 导入器只读这些 V2 路径：`_runtime/plan/tasks_export.json`、`_runtime/plan/roster.json`、`_runtime/deliveries/<批次>/`（STARTED 时间、交付文件、report/evidence/DONE/BLOCKED 标记）、`evidence.json` 中的验收条目（兼容多种历史结构，缺省状态视为已完成，待办状态含 open/partial 等）。
- 真实快照导入结果（2026-12-26 11:03）：主线 3、里程碑 5、任务 14、验收项 57、事件 48、执行体 10、派发包 21。
- 事件流 `GET /api/v1/events?after_seq=` 可做增量同步；导入器写入的事件与运行期事件共享同一 `seq` 序列。

## 6. 已知限制

- **单进程单 worker**：`EventBroker` 为进程内广播，多 worker 时 SSE 只会收到本进程发布的事件；接入 V2 多实例时需改为跨进程/外置通道（接入方案 §4 给出路径）。当前 W3 部署为单 worker。
- **无登录体系**：看板用“当前身份”下拉模拟操作者（仅影响前端按钮可用性），后端始终强制 `X-Actor` 校验；经 V2 网关访问时外层由网关口令/Basic 保护，网关口令会话 Cookie 对 `/p/taskcenter/` 的写接口也放行（仅该前缀）。
- **子路径部署**：前端用 hash 路由 + 相对资源 + `appRoot()/apiRoot()` 自适应；根路径直连、Vite 5174 代理、网关 `/p/taskcenter/` 三种访问方式共用同一构建产物。经网关时的令牌头请用 `X-TC-Token`（`Authorization` 被网关占用为 Basic）。
- 导入器对历史 `evidence.json` 的验收项采用“缺省完成”的宽容推定，进度可能高于实际，需在接入前由 W2 复核一次。
- 任务中心与 V2 现有 hub 任务库当前**并行运行**：V2 hub 仍回写 `_runtime/plan/tasks_export.json`，任务中心尚未开启反向导出覆盖，避免双写冲突；切换为唯一事实源的步骤见 `docs/03-W3部署与网关接入记录.md` §6。
