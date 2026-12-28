# 任务中心（Task Center）— V2 独立子项目

> v2.7.0：「触发调用」页新增「定时任务开关 · 马维斯（TTT · 6 条 A/B）」：列出 TTT 马维斯 `schedules/*.yaml` 六条定时（状态/cron/上次执行），可逐条或全部停用/启用（改 yaml `status` 1/0）；接口 `GET/POST /api/v1/trigger/marvis-timers`（写仅 Owner）；上游 TTT trigger_server 增 `/api/marvis/timers`。注意：马维斯是否热读 yaml 未证实、其定时自 12-26 16:20 停摆。
> v2.6.0：「触发调用」页新增「定时任务开关」（列出 TTT 本机 WorkBuddy 自动化，可逐条/全部 停用(PAUSED)/启用(ACTIVE)；接口 `GET/POST /api/v1/trigger/timers`，写操作仅 Owner）；上游 TTT trigger_server 增 `/api/timers`。
> v2.5.0 新增「触发调用」页（`/trigger`）：点按钮→任务中心转发到 TTT 触发台（`127.0.0.1:18891`，ssh -R）→ trigger.py 以 UI 注入直接叫醒 WorkBuddy W1 / 马维斯 M1~M3；接口 `/api/v1/trigger/presets|recent|POST /trigger`（写操作仅 Owner），上游由 `TASK_CENTER_TRIGGER_UPSTREAM` 配置。
> v2.4.0：执行体规则页新增「建立定时任务的提示词」（按 WorkBuddy 四档 / 马维斯 A·B / W3 事件驱动生成整段建任务提示词，可复制或写入 `<槽位>-schedule.md`；schema v6 增 trigger_minutes / rrule / task_count / schedule_state / managed_schedule_prompt）。
> v2.3.0 新增「执行体规则」页：管理 TTT / 移动云电脑 / 腾讯云 3 台机器与 W1~W3、M1~M6 共 9 个槽位的特点职责、共享目录、盘符映射、SSH / 外网 / GitHub 设定；按设定生成提示词并写入 `_runtime/plan/executor-prompts/<槽位>.md` 与 `executor-rules.json`（接口 `/api/v1/executors*`，写操作仅主控 / Owner）。

> 位置：`projects/task-center/`（云匠矩阵 V2.0 仓库内）
> 版本：2.0.0 ｜ 状态：开发完成，待验收；验收通过后按 `docs/02-验收清单与接入方案.md` 接入 V2
> 边界：本项目的开发过程不修改 V2 任何现有文件，只**只读**导入 `_runtime/` 下的任务快照。

## 1. 目标与能力

把 V2 原先散落在 `_runtime/plan/tasks_export.json`、`deliveries/*/evidence.json` 与 wiki/dispatch 文档里的任务信息，收拢为一个有主线、有分级、有状态机、可实时上报、可树形展示的任务中心：

| 需求 | 实现 |
|---|---|
| 任务要有主线 | 四级树：**主线（mainline）→ 里程碑（milestone）→ 任务（task）→ 验收项（subtask/AC）**；提供 `ML-*` / `MS-*` / `T-*` 自动编号与依赖关系（`depends_on`，带防环校验） |
| 要有分级 | 三级维度：层级（主线/里程碑/任务/验收项）+ **类别**（元工具 / 作业项目 / 仓内工具，与状态、优先级正交）+ 优先级 **P0~P3**（附 SLA 小时数、截止时间） |
| 有状态管理 | 8 个状态 `todo / started / blocked / review / accepted / rejected / done / cancelled`；**唯一写入口** `POST /tasks/{id}/transition`，10 条显式迁移（动词 start/resume/rework/reopen/block/submit/accept/reject/merge/cancel），带角色约束、必填原因、验收项全完成门禁、终态不可流转；全部变化写入 append-only 事件流水（`seq` 全局自增） |
| 执行 AI 实时更新 | REST `POST /tasks/{id}/transition|progress|comment`、验收项 `POST /subtasks/{id}/complete`、心跳 `POST /agents/{id}/heartbeat`；看板侧 **SSE** `/api/v1/stream`（断线自动重连、6s 轮询兜底）；执行体侧 `taskctl` 命令行（标准库 urllib，零依赖） |
| 提供操作接口 | REST `/api/v1/*`（27 个端点）+ Swagger `/api/docs` + `taskctl` 命令行 + 前端「接口指南」页（可复制 curl/示例） |
| 树形结构显示 | Vue 3 + **Element Plus `el-tree`**（`node-key=uid` 虚拟滚动关闭，容器级展开/折叠，搜索与状态/执行体筛选前端实时重算统计） |
| Vue 选组件库 | **Element Plus 2.x**（见 §3 选型理由）；项目图表库 **AntV G2 5 + G6 5**（见 §3、§8） |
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
│  │  ├─ executors.py 执行体规则管理：3 机器 + 9 槽位设定、提示词合成与托管写入
│  │  ├─ seed.py      默认执行体 W1/W2/W3/mavis-1~6/owner 与空库起步主线
│  │  ├─ schemas.py   Pydantic v2 请求体
│  │  ├─ app.py       FastAPI 路由、鉴权、SSE、静态托管、Swagger
│  │  └─ cli.py       taskctl 命令行客户端
│  └─ tests/          pytest（39 项：状态机 / API / 实时 / 导入器 / 任务三类）
├─ web/               Vue 3 + TS + Vite + Pinia + Element Plus + AntV G2/G6
│  ├─ src/views       TreeView / OverviewView / AgentsView / ApiGuideView
│  ├─ src/components  StatsBar / MainlineSidebar / TreeNode / TaskDrawer /
│  │                  ActionDialog / EntityDialog / TaskFormDialog / StateTag /
│  │                  GanttTimeline（自绘时间条）
│  ├─ src/components/charts  StatusByCategoryChart / WorkloadChart（G2）、DependencyGraph（G6 按需加载）
│  ├─ src/stores/task.ts  状态、筛选、SSE/轮询、动作调用
│  ├─ src/lib/viewport.ts useIsMobile/useMediaQuery（768px 手机断点，供抽屉尺寸、树缩进等）
│  └─ dist/           已构建的静态产物（由后端托管，单端口访问）
├─ scripts/start.py   启动脚本（后端 + 已构建前端，默认 127.0.0.1:8900）
├─ data/              taskcenter.db（SQLite，运行时生成，不入库）
└─ docs/              README、验收清单与接入方案、部署记录、screenshots/（桌面/手机截图）
```

## 3. 技术栈与组件库选型

| 层 | 选型 | 理由 |
|---|---|---|
| 后端 | Python 3.12、FastAPI 0.138、uvicorn、Pydantic v2、标准库 sqlite3 | 与 V2 现有技术栈一致，环境已装，不引入新依赖；单文件 SQLite 便于单机/双机同步 |
| 实时 | SSE（`text/event-stream`）+ `EventSource` + 6s 轮询兜底 | 单向服务端推送足够看板场景；比 WebSocket 简单，穿透反向代理容易，断线重连带 `retry`/`Last-Event-ID` 语义 |
| 前端 | Vue 3.5 + TypeScript 5.7 + Vite 6 + Pinia 3 + vue-router 4 | 与 V2 `RS/unified_platform/web` 控制台同栈，团队无须第二套心智模型 |
| 组件库 | **Element Plus 2.14**（`@element-plus/icons-vue`、中文 locale、SCSS 主题变量定制主色 `#3451b2`） | ① 任务中心核心是树，`el-tree` 成熟支持懒展开、勾选、过滤、节点插槽，能直接承载“主线-里程碑-任务-验收项”四级异构节点自定义行；② 表格（`el-table`）、抽屉（`el-drawer`）、表单校验、对话框、时间线、消息提示等交付态组件齐全，可少写大量基础件；③ Vue 3 生态使用面最广、文档与中文资料最全，后续 V2 其他页面复用成本低；④ 支持按需/主题定制，不牺牲视觉一致性。备选 Naive UI 更轻但生态与团队熟悉度不及 Element Plus；Ant Design Vue 体量更大且无障碍细节一般，故未选 |
| 图表库 | **AntV G2 5.4.9**（统计图：堆叠条形/柱状）+ **AntV G6 5.1.1**（关系图：dagre 有向图） | ① 同为 AntV 体系、TypeScript 原生、与 Vue 3 无强绑定；② G2 的图形语法 + stackY/transpose 足以覆盖状态分布、执行体负载等项目管理统计图，体积按路由懒加载；③ G6 内置 `antv-dagre` 层次布局，适合任务依赖 DAG，本期按需动态加载（仅存在 `depends_on` 时加载代码块）；④ 甘特图未用 G2：G2 5 的 `interval` 只支持 band 轴、不支持时间区间，改用自绘 HTML 时间条（见 §8.3）。备选 ECharts 生态更大但图表类型固化、与 AntV 体系割裂 |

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
python -m pytest -q --basetemp="../data/_pytest_tmp"   # 39 passed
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

## 7. 界面与移动端适配（2026-12-26 更新）

> 截图见 `docs/screenshots/`（`desktop-tree.png`、`desktop-drawer.png`、`mobile-tree.png`、`mobile-tree-filters.png`、`mobile-drawer.png`、`mobile-agents.png`、`mobile-guide.png`）。

### 7.1 视觉升级

- 设计变量集中在 `web/src/styles/app.css`：靛蓝主色 `#3451b2` + 紫色点缀 `#8b5cf6` 的纵向渐变（品牌标、树标题竖条、指标卡顶部细线）；页面底色改为顶部两处低饱和径向光晕；卡片圆角 14px、双层低对比阴影；顶栏改为半透明白 + 磨砂（`backdrop-filter`）；导航与身份控件统一为胶囊圆角。
- 指标卡 `StatsBar`：用语义色变量 `--tone / --tone-soft` 驱动图标底色与顶部细线；副文案最多两行（完整内容走 `title`）；桌面 hover 轻微上浮。
- 任务抽屉 `TaskDrawer`：头部顶部新增**状态色细条**（`--st-color`），一眼识别当前状态；桌面保持 660px。
- 可访问性：侧栏主线/风险按钮补充 `:focus-visible` 焦点环；按钮按压有 1px 位移反馈。

### 7.2 断点与移动端布局（`≤ 768px`，与 `web/src/lib/viewport.ts` 的 `useIsMobile()` 一致）

| 区域 | 桌面 / 平板 | 手机（≤768px） |
|---|---|---|
| 顶栏 | 品牌 + 横向导航 + 实时胶囊（完整文案）+ 身份选择（编号 · 名称）+ 令牌按钮 | 品牌 + 实时胶囊（呼吸点 +“实时/轮询/离线”）+ 身份选择（仅编号，宽 108px）+ 令牌按钮；隐藏横向导航 |
| 导航 | 顶栏 `RouterLink` | **底部固定标签栏**（任务树 / 执行体 / 接口指南，48px 触摸高度，适配 `env(safe-area-inset-bottom)`）；回到任务树时自动展开主线/里程碑 |
| 总览指标 | 6 列网格（≤1400px 3 列） | 横向滑动卡片（`scroll-snap`，158px/张），隐藏滚动条，一行展示 |
| 侧栏主线 | 284px 纵向列表 | 横向滑动卡片（154px/张，含进度条），隐藏计数胶囊 |
| 侧栏风险 | 最多 270px 滚动列表 | 默认只显示前 2 条 +「查看全部 N 项」展开/收起 |
| 树工具栏 | 标题行 + 筛选行 + 视图操作 | 新建按钮三等分整行；搜索框 +「筛选」折叠开关（角标显示生效的非关键字筛选数），状态/执行体/隐藏已完成/清除收进折叠区；展开/折叠/刷新三等分 |
| 树节点 | 单行紧凑行 | `el-tree :indent="10"`；任务行改为三列网格——第一行「编号 / 状态 / 标题（最多两行）」，第二行「头像+负责人 / 验收项计数 / 进度条+百分比」，有可执行动作时第三行整行等宽按钮（32px 高）；主线/里程碑行隐藏编号与计数胶囊；验收项行隐藏证据摘要、标题两行截断；小屏禁用 tooltip |
| 任务抽屉 | 660px 右侧抽屉 | `size="100%"` 全屏抽屉；头部、按钮、验收项操作按钮加高到 30–38px；验收项操作换行到整行；meta 网格 2 列（≤420px 单列） |
| 弹窗 | 480px / 680px 居中 | 最大宽度 `100vw - 20px`，顶部 4vh；新建主线/里程碑与新建任务的 2/3 列栅格在 ≤560px 折为单列 |
| 执行体页 | 两列栅格 + 粘性事件流 | 单列；执行体条目「头像 + 主信息」一行、状态区折到下一行并左对齐；事件流取消内部滚动（随页面滚动） |
| 接口指南 | 4 列信息卡 + 左右两栏 | 信息卡单列；代码块字号 11px 并保持块内横向滚动；状态机换行；接口表隐藏描述/权限列，仅保留方法 + 路径 |

### 7.3 移动端输入与安全区

- `index.html`：`viewport-fit=cover`、`theme-color`、`apple-mobile-web-app-*`、`format-detection=telephone=no`。
- 手机端所有输入框/文本域/选择器字号 ≥16px，避免 iOS 聚焦自动放大；`html` 设 `text-size-adjust: 100%`；`body` 关闭点击高亮并隐藏横向溢出。
- 底部标签栏占位：`.app-main` 手机端 `padding-bottom: calc(82px + env(safe-area-inset-bottom))`。

### 7.4 验证记录（2026-12-26 15:30 前后）

- `vue-tsc --noEmit` 通过；`vite build` 成功；`pytest` 39 项通过（含 §8 的类别用例）。（本节为 15:30 视觉/移动端改版时的记录，当时后端未改动。）
- 用 Chromium 无头 + CDP 在 **1440×1000 / 820×1180 / 390×844（DPR 2）/ 360×780** 四档实测：任务树、任务抽屉、执行体页、接口指南均无横向溢出（390/360 宽度下 `scrollWidth == clientWidth`）；360px 顶栏右侧控件右缘 348px，不挤压品牌。
- 经公网网关 `http://49.233.165.182:8000/p/taskcenter/` 以 390×844 复测：任务树 14 项正常渲染、SSE 显示「实时」、身份 W1、抽屉可打开。
- 修复顺带发现的既有问题：从「执行体 / 接口指南」切回「任务树」时树默认全部折叠（`displayTree` 监听缺 `immediate`，切回时数据已在 store 中不再触发初始化），已在 `TreeView.vue` 修复。

### 7.5 回滚

W3 上保留上一版前端产物于 `C:/rhgc/task-center/web/dist_prev/`；回滚只需将 `dist_prev` 改名回 `dist`（静态文件热生效，无需重启服务）。仓库内 `web/dist/` 按 RS 约定入库，可用 git 对比/回退。

## 8. 任务三类与概览页图表（2026-12-26 18:xx 更新，数据库 schema v2）

### 8.1 三类定义

任务在 **状态**（推进到哪一步）、**优先级**（多急）之外，新增第三个与两者正交的分类维度 `category`：

| 值 | 名称 | 颜色 | 定义 | 当前数据 |
|---|---|---|---|---|
| `meta` | 元工具 | `#3451b2` | V2 本体：元项目、管理台、四域框架、模式库、核验/复核/治理 | 7 条（M4-01、M5-01、M6-01、W2-REV-M1/2/3-01、W3-ACCEPT-01） |
| `project` | 作业项目 | `#0f766e` | **被 V2 管理的作业项目**：`rhgc-projects` 下 product / demo 项目（代码不在 V2 仓） | 0 条（待录入） |
| `tool` | 仓内工具 | `#b45309` | V2 自用、但代码在 V2 仓内的工具：RS / CD / KB / 任务中心 / 网关 / 看护 | 7 条（M1-03、M1-04、M2-03、M2-04、M3-03、M3-04、V2-TASK-HUB） |

- 默认值 `meta`；`domain.py` 持有 `CATEGORY_META`（label / color / desc）与 `CATEGORY_ORDER = ["meta","project","tool"]`。
- 历史任务回填规则 `infer_category(task_id)`：`M1-/M2-/M3-` 与 `V2-TASK-HUB` → `tool`；`M4-/M5-/M6-/W2-/W3-` 及其余 → `meta`。
- 类别由主控 / Owner 通过 `PATCH /api/v1/tasks/{id} {"category":"project"}` 或 `taskctl category T-xxx project` 调整，变更写入 `task.updated` 事件（`fields:["category"]`）。

### 8.2 数据与接口变更（向后兼容）

- **数据库**：`SCHEMA_VERSION = 2`。`Database._migrate()` 启动时检查 `PRAGMA table_info(tasks)`，缺 `category` 时 `ALTER TABLE tasks ADD COLUMN category TEXT NOT NULL DEFAULT 'meta'`，按 `infer_category` 回填历史任务并创建 `idx_tasks_category`（旧 v1 库直接启动即自动迁移，幂等；有专门用例覆盖 v1→v2）。
- **API**：
  - `POST /api/v1/tasks` 请求体新增可选 `category`（默认 `meta`）；`PATCH /api/v1/tasks/{id}` 可改 `category`；非法值返回 **422 `invalid_category`**。
  - 任务对象（树节点 / 详情 / 列表）新增展示字段：`category / category_label / category_color / category_desc`。
  - `GET /api/v1/tree?category=tool|project|meta|all`、`GET /api/v1/tasks?category=` 支持按类别筛选（`q` 关键字同时匹配 `category_label`；类别标签参与关键字搜索）。
  - `GET /api/v1/meta` 新增 `categories: [{value,label,color,desc}]`。
  - `GET /api/v1/summary` 新增 `by_category: [{category,label,color,total,by_status{8 状态计数}}]`（固定按 `meta/project/tool` 顺序返回三类，无任务时计数为 0）。
- **导入器** `importer.py` 导入时写入 `category = infer_category(key)`。
- **CLI**：`taskctl tree --category`、`taskctl tasks --category`、新增 `taskctl category <task> <meta|project|tool>`；`show` 第二行显示类别。
- **兼容性**：旧客户端不传 `category` 不受影响；旧库自动迁移；`web/dist` 单产物继续同时支持根路径、Vite 代理与网关 `/p/taskcenter/`。

### 8.3 前端：类别标识与概览页图表一期

- **类别落地**：任务树每个任务行新增类别小标签（类别色浅底 + 边框，手机端并入第一行四列网格「编号 / 状态 / 类别 / 标题」）；筛选区新增「类别」下拉（带各类任务数）；任务抽屉头部与「任务信息」增加类别；新建任务弹窗第一行三列改为「所属里程碑 / 任务类别（附定义说明）/ 任务编号」；树底部图例增加类别色块；搜索匹配类别标签。
- **概览页 `/overview`**（顶栏「概览」、手机底部标签栏第一项）：5 项 KPI（任务总数、完成率、平均进度、验收项完成率、执行体在线）+ 三张类别卡片（总数、状态构成条、进行中/待验收/完成/完成率，点击跳转任务树并预置类别筛选）+ 5 张图：
  1. **里程碑节奏（自绘 HTML 时间条，`GanttTimeline.vue`）**：按主线分组、每行一个任务，分段绘制 创建→开始（灰）、执行（蓝渐变）、提交→验收（琥珀）、验收通过→完成（绿）、已取消（灰斜纹）；未结束段以当前时刻为右端点并叠加斜纹；红色虚线为当前时刻；待开始任务画创建时点圆点；悬停显示各阶段时间，点击行打开任务抽屉。桌面 5 档时间刻度，手机折叠中间刻度并压缩标签列。
  2. **三类任务 × 状态分布（G2）**：`coordinate transpose` + `interval stackY`，x=类别、y=数量、color=状态（状态色取自 `/meta`）；图例自绘（HTML）以统一风格并规避 G2 图例尺寸不可控。
  3. **执行体负载（G2）**：`interval stackY` 堆叠柱状图，x=负责人（assignee，空为「未指派」）、y=任务数、color=状态；数据来自 `store.allTasks`（不受树筛选影响）。
  4. **验收项完成率（自绘进度条 + 数字）**：按类别汇总 `subtask_done / subtask_total`，列出任务数、已设/未设验收项数以及全部任务合计。
  5. **任务依赖关系（G6 5，按需加载，`DependencyGraph.vue`）**：`antv-dagre` LR 布局绘制「前置 → 后继」有向图，节点按状态着色、标签为任务编号，支持拖拽/缩放；**当前数据 `depends_on` 全为空时显示空态说明，且不加载 G6 代码块**；已用临时依赖（3 条边）实测渲染通过后恢复。
- **响应式**：≤1180px 图表网格与 KPI 折行；≤768px 全部单列、KPI 两列（第 5 项占满整行）、类别卡片单列、甘特去掉横向滚动直接在容器内缩放时间轴、G2 图高度略降；概览页所有卡片与树页共用 `--tc-*` 变量。
- **图表运行时**：`@antv/g2 5.4.9`、`@antv/g6 5.1.1`（`web/package.json`）。**G2 与 G6 均为按需动态加载**：`OverviewView` 路由块仅 22.84 kB（gzip 8.47 kB，含甘特与验收项自绘组件），进入概览后 `import("@antv/g2")` 异步加载 G2（拆为 `index.esm-*.js` 694.37 kB + `esm-*.js` 630.88 kB）；G6 仅在存在 `depends_on` 边时 `import("@antv/g6")`（`esm-*.js` 745.54 kB，gzip 223.91 kB）；主包 1,099.17 kB（gzip 363.48 kB，与上一版相当）。这样在无 gzip 的公网网关链路（实测 1MB≈3.5–4s）下，概览页骨架与甘特先渲染，统计图在 G2 块到位后填充。每次 `summary/tree` 刷新时 G2 实例销毁重建（`autoFit` 自适应容器），组件卸载时 `destroy()`。
- **截图**：`docs/screenshots/overview-desktop.png`、`overview-mobile.png`、`tree-desktop.png`、`tree-mobile.png`、`drawer-desktop.png`（另 `desktop-tree.png` 等为上一版保留）。

### 8.4 测试与验证

- 新增 `backend/tests/test_category.py`（12 项）：`/meta` 三类清单、默认 `meta` 与展示字段、创建带类别与事件、非法类别 422、PATCH 类别 + `task.updated` 事件 + 幂等空更新、非 Owner 403、`/tree` 与 `/tasks` 按类别筛选与 `q` 匹配类别标签、`/summary by_category` 与状态细分、`infer_category`、`normalize_category`、v1 库迁移回填（`DROP COLUMN category` 后重新打开，含幂等复开）、导入器分类。合计 **39 passed**。
- 前端 `vue-tsc --noEmit` 通过、`vite build` 通过；无头 Chromium（1440×900 / 390×844 DPR2）实测概览页、任务树、抽屉、新建弹窗，无控制台错误、无横向溢出；G6 依赖图在临时 3 条依赖下渲染 6 节点 3 边。

## 9. AI 知识改进点与 A1 / A2 落地（2026-12-26 20:xx 更新，接口向后兼容）

### 9.1 背景与范围

`meta/patterns/` 现有 14 个主题、**84 张模式卡**（7 张 adopted、77 张 verified，口径见 `meta/patterns/00-能力图谱.md`）。逐卡核对任务中心现状后，筛出 **10 条可直接借鉴的改进点**：优先改进 **A1~A7**（引用 P-68 / P-37 / P-77·P-19 / P-15 / P-60 / P-84 / P-04），低优先 **B1~B3**（P-26 / P-27 / P-54）；另有 5 项“已对齐（不必改）”（8 状态值、依赖防环、验收项全完成才可 submit、终态锁定、append-only + seq + 角色分离/心跳/WAL 等）。

本轮范围：**A1、A2 落代码并部署 W3；A3 口径变更不落代码，在页面上标记「待拍板」；其余 7 条保持 `open`**。正式升级流程（卡片 `verified → adopted`、`meta/catalog.json` 记 D-xx）**未执行**，`process.formal_upgrade_pending = true` 待 owner 确认；`meta/patterns` 卡片与 `meta/catalog.json` 本轮未改。

### 9.2 A1 / P-68：SSE 有界队列、溢出显式断开与 Last-Event-ID 续传

| 项 | 落点 | 说明 |
|---|---|---|
| 有界队列 | `broker.py` `EventBroker(capacity)` | 每订阅者 `Subscriber(queue=asyncio.Queue(maxsize=capacity))`；容量来自配置 `sse_capacity` |
| 单次编码扇出 | `EventBroker.encode_event / publish` | 一条事件只拼帧一次（`id: <seq>\nevent: task_event\ndata: {json}\n\n`），同一字符串投递给所有订阅者 |
| 溢出显式断开 | `EventBroker._overflow` + `app.py /stream` | 慢消费者队列满：移出广播集合、`overflow_total += 1`、清空积压、只投递一帧 `event: overflow`（`{seq, capacity, reason:"subscriber_overflow"}`），生成器发出后 `break` 显式断开；`notify()` 控制消息同规则 |
| 续传 | `GET /api/v1/stream` + `service.replay_events` | 读标准请求头 `Last-Event-ID`（或 `?last_event_id=`）：**先订阅再回放**，`after_seq` 之后最多 `sse_replay_limit` 条按 seq 顺序补发，与队列按 `high_water` 去重；超过上限不回放，只发 `overflow{seq, since, limit, reason:"replay_truncated"}` 再发 `hello{seq, replayed:0}`；正常回放后 `hello{seq, replayed:N}`；无游标时 `hello{seq, replayed:0}` |
| 响应头 | `/stream` | `Cache-Control: no-cache, no-transform`、`X-Accel-Buffering: no`、**`X-Content-Type-Options: nosniff`**、`Connection: keep-alive`；空闲 15s 发 `: ping` |
| 配置 | `config.py` | `TASK_CENTER_SSE_CAPACITY`（默认 1000）、`TASK_CENTER_SSE_REPLAY_LIMIT`（默认 500）；`GET /api/v1/health` 新增 `sse_capacity / sse_overflow_total / sse_replay_limit` |
| 前端 | `stores/task.ts` | `EventSource` 新增 `overflow` 监听：切轮询 + `startPolling()` + `refresh()` + `loadRecentEvents()`；EventSource 自动重连时浏览器自带 `Last-Event-ID`，服务端据此回放 |

### 9.3 A2 / P-37：`next` 确定性选择与写范围冲突门

- **写范围归一化** `_scope_root`：小写、正斜杠、去 `./` 前缀与 `/**`、`/*` 后缀、去尾 `/`；`_scope_overlap` 按路径段判重叠（相等或目录前缀 `a.startswith(b + "/")`）。
- **冲突门** `_scope_conflicts` / `_require_no_scope_conflict`：同里程碑内 `todo/started` 任务（排除自身）写范围重叠 → **409 `scope_conflict`**，`detail = {milestone_id, conflicts:[{task_id, title, status, status_label, overlaps:[{ours, theirs}]}]}`。`POST /api/v1/tasks` 在依赖防环后校验；`PATCH /api/v1/tasks/{id}` 仅在非终态任务且 `write_scope` / `milestone_id` 变更时校验；**导入通道 `source="import"` 豁免**（历史快照允许保留重叠）。
- **下一任务** `_pick_next` / `get_next_task`：候选 = `todo` 且依赖全部 `done`（带 `?agent=` 时再限定 `assignee`）；排序 = **优先级 `P0→P3` → 依赖数（少优先） → 任务编号**；每个候选附 `depends_on_count`、`parallel`（`write_scope` 非空且不与在制 `started` 任务冲突）、`scope_conflicts`。
  - `GET /api/v1/next[?agent=]` → `{generated_at, agent|null, rule, candidates, next}`；未登记的 `agent` → **404 `agent_not_found`**。
  - `GET /api/v1/agents/{id}/work` 新增 `next`、`next_rule` 与 `hints.next`。
  - CLI：`taskctl next [--agent X] [--all] [--json]`（打印排序规则、候选与 `[P 可并行]` 标记）。

### 9.4 改进点目录、接口与「改进点」页

- **生成脚本** `scripts/build_improvements.py`（人工整理 `PICKS`（A1~A7 / B1~B3）、`ALIGNED`（5 项）、`USAGE`、`PROCESS`，解析 `meta/patterns/P-*.md` 头部的状态、状态说明、主题、V2 落点、主参照、复核级别与标题）→ 输出只读快照 `backend/taskcenter/improvements.json`；`--check` 忽略 `generated_at` 比较，可在改动后校验是否需重建。
- **后端** `backend/taskcenter/improvements.py`：只读快照 + 运行期用任务 `tags` 关联（含 `A1` 或 `improvement:A1` 即视为该改进点的关联任务）。
  - `GET /api/v1/improvements?status=&group=&q=`：状态 `open`（待评估）/ `adopted`（已采纳·实施中）/ `implemented`（已落地），分组 `high`（A1~A7）/ `low`（B1~B3），`q` 匹配编号、标题、做法、现状、建议、卡号与卡片标题；非法值 **422 `invalid_status` / `invalid_group`**。返回 `summary{total, filtered, high, low, by_status, implemented, open, linked, decision_required}`、`items`（含 `cards / card_meta / aligned_tag / decision / implemented / linked_tasks`）、`aligned`、`usage`、`process`、`source`（84 卡 / 7 adopted / 77 verified / 引用 11 张）。
  - `GET /api/v1/improvements/{id}`（编号大小写归一；不存在 **404 `improvement_not_found`**）。
  - `POST /api/v1/improvements/{id}/task`（owner 权限，body 可省略；可指定 `milestone_id / assignee / reviewer / priority / actor`）：**幂等**——已有带标签的关联任务直接返回 **200 `created:false`**，否则 **201 `created:true`**。默认落入里程碑 `MS-IMPROVE`（名「改进点落地（AI 知识模式卡）」，不存在时自动建在 `ML-HUB` 主线；无主线 **409 `milestone_required`**）；任务 `title = "<编号> <标题>"`、`description` 含来源/做法/现状/建议/待拍板、`refs = 引用卡号`、`tags = ["improvement", "<编号>"]`，类别沿用改进点类别（tool 等），优先级默认 high→P1 / low→P2。部署后 20:17–20:18 由 W1 在生产库通过页面把 **A3、B3** 转为任务（**T-001 `A3 …`（todo / P1）、T-002 `B3 …`（todo / P2）**，自动创建里程碑 `MS-IMPROVE`，`linked` 0→2、任务数 14→16；其余 8 条未转）。幂等行为已在 pytest 临时库与本机 8900 本地库验证。
- **CLI**：`taskctl improvements [--group high|low] [--status open|adopted|implemented] [--q 关键字] [--json]`；`taskctl improve-task <编号> [--milestone M] [--assignee X] [--reviewer Y] [--priority P?] [--actor W1] [--json]`。
- **前端** `web/src/views/ImprovementsView.vue`（路由 `/improvements`，顶栏「改进点」+ 手机底部标签栏第 3 项，标签栏现为 5 项：概览 / 任务树 / 改进点 / 执行体 / 接口指南，390px 下每项 72px 无溢出）：
  - 5 项 KPI（改进点 10、已落地 2/10、引用模式卡 11/84、关联任务、已对齐 5）；
  - 筛选条：搜索（220ms 防抖）、分组 tab（全部 10 / 优先改进 7 / 低优先 3）、状态下拉、显示计数、清空筛选；
  - 改进点卡片：编号、优先级/状态/类别 pill、待拍板标记、「转为任务」按钮（非 owner 点击会显示 403 错误提示）、模式卡 chips（`verified/adopted` + V2 落点）、三栏「做法（借鉴）/ 我们当前情况 / 建议改法」、待拍板说明、已落地区块（时间、summary、接口 chips、测试文件）、关联任务 chips（点击跳任务树并打开抽屉 `#/?task=ID`）；
  - 底部两栏「已对齐（不必改）」与「怎么用这些结论」+ 流程提示 + 快照时间与生成命令；≤1180px / ≤768px 响应式（KPI 两列、三栏改单栏、按钮占满行）。
  - 接口指南页同步补充 `/next`、`/improvements` 三个接口、`409 scope_conflict` 与 SSE 的 P-68 语义说明。
- **当前状态**：A1、A2 = `implemented`（带落点/接口/测试清单）；A3 带 `decision` 文本（**待 owner 拍板**：① 执行体只提交证据、验收人在 accept 时确认；② 保留执行体/负责人可勾但 `submit` 增加证据门），且已转为任务 **T-001**；B3 已转为任务 **T-002**；A7 引用已 adopted 的 P-04；其余 8 条 `open`。生产 `linked = 2`。

### 9.5 测试、构建与截图

- 后端新增 `backend/tests/test_next_scope.py`（5 项：未登记 agent 404、确定性排序与 `/agents/{id}/work` 集成、优先级→依赖数→编号、并行资格与 started 冲突、创建/更新的 409 写范围门）与 `backend/tests/test_improvements.py`（3 项：目录结构与 summary、筛选与错误码、转任务权限 + 201/200 幂等 + 字段落点）；`test_realtime.py` 新增有界队列溢出/单次编码用例与两个真实 uvicorn SSE 用例（Last-Event-ID 回放 61~64 之类增量、回放超限 `replay_truncated` 且 overflow 先于 hello），`conftest.py` 的 `task_payload` 默认 `write_scope` 改为 `[]`（避免多任务共用夹具撞冲突门）。合计 **49 passed**。
- 前端 `pnpm typecheck` 通过、`pnpm build` 通过（`ImprovementsView-vI24VY4M.js` 11.06 kB gzip 4.49 kB + CSS 10.43 kB；入口 `index-B1t5idBS.js` 1,100.72 kB，G2/G6 仍按需加载）。
- 无头 Chromium（1440×900 / 390×844）实测：改进点页 10 张卡片、`scrollWidth == clientWidth`、无控制台错误；点「转为任务」（本地库 B1）toast「已创建任务 T-001：…」、KPI 关联任务 0→1、按钮变「再转任务」；概览页、接口指南回归无错误。截图：`docs/screenshots/improvements-desktop.png`（1440×3868 整页）、`improvements-mobile.png`（390×844）。
- 公网网关复测见 `docs/03-W3部署与网关接入记录.md` §9。

### 9.6 待办

- **需 owner 拍板**：A3 两个口径选项；是否走正式流程把 P-68 / P-37 等卡从 `verified` 升 `adopted` 并在 `meta/catalog.json` 记 D-xx。
- **后续改进点**（均为 `open`）：A4（P-15 审批是暂停不是失败：乐观锁 / 幂等键与身份边界）、A5（P-60 handoff 控制权转移：显式事件与可达性）、A6（P-84 安全重启与双探针：`/healthz` `/readyz`、排空预检）、A7（P-04 掉线占卡只披露不自动回收：stale / overdue 风险与显式 reap）、B1（P-26 敏感信息脱敏：事件/评论/证据的密钥形态掩码）、B2（P-27 待办老化提醒：待验收老化/阻塞/超期走通知或 webhook）、B3（P-54 用量口径：任务可选 usage 字段，未知不补 0，**已转任务 T-002**）。A3 待拍板口径已对应任务 **T-001**（MS-IMPROVE 里程碑下，todo）。
- 公网网关对静态资源未做 gzip（入口 JS 1.1 MB 约 3–4 s）；实测偶发一次入口 JS `ERR_CONNECTION_RESET`，重试即恢复，建议后续加压缩或重试。

## 10. 第二批改进点落地：A3 / A4 / A5 / A6 / A7 / B1 / B3（2026-12-26 21:43 更新，版本 2.1.0）

### 10.1 范围与口径

第二批把改进点从 2 条推到 **8 条 implemented + 1 条 adopted（A4 实施中）+ 1 条 open（B2）**；对应任务 **T-001（A3）、T-002（B3）** 已在生产库按状态机推进到 `done`（accept 由 W2 复核、merge ref `b86f55e`）。**A3 采用口径 ②**：保留执行体/负责人可勾选验收项（勾选归属不变），`submit` 增加证据门；口径 ①（验收项只归评审者、accept 时确认）保留为后续可选。代码已合入 GitHub `guojingsong/task-center` master `b86f55e`（98 文件，+10091/-446，66 passed）。

### 10.2 各改进点落点（v2.1.0）

| 项 | 内容 | 接口 / 事件 | 测试 |
|---|---|---|---|
| A3 / P-77·P-19 | 证据门：submit 前每个已完成验收项必须有 `evidence`（409 `evidence_missing`，detail.missing 列缺项）；完成可带 `tests:{cmd, exit_code}`，退出码非 0 返回 409 `tests_failed`（失败不记账），tests 存 `subtasks.tests` 并进完成事件；评论 `kind=ruling` → `task.ruling`（标签「裁定（Ruling）」） | `POST /tasks/{id}/transition`、`POST /subtasks/{sid}/complete`、`POST /tasks/{id}/comment` | test_evidence_ruling.py |
| A4 / P-15（部分） | transition 支持 `expected_version` 乐观锁（不符 409 `version_conflict`）与 `idempotency_key` 幂等键（同 key 重放返回 `idempotent_replay:true`，不重复写事件、不再推进版本；同 key 他用 409 `idempotency_conflict`；幂等先于乐观锁）；schema v3 新增 `idempotency_keys` 表。**未做**：身份边界（网关写认证身份 / 执行体短令牌），待 owner 拍板 → 状态 adopted | transition + schema v3 | test_idempotency.py |
| A5 / P-60 | `POST /tasks/{id}/handoff`（`{to, reason, note?}`）：仅当前负责人或主控；终态/未指派/同人 409；写 `task.handed_off`（from/to/reason/by/target_online），目标离线只带 `warnings:["target_offline"]` 不阻止；抽屉「转交」+「交接记录」区块；`taskctl handoff` | handoff | test_handoff_usage.py |
| A6 / P-84 | 顶层 `/healthz`（存活，不触库）与 `/readyz`（就绪：`BEGIN IMMEDIATE` 探库可写 + broker + 非探针在途请求数；未就绪 503 + `{ready:false, coreReady, failing:[…]}`；`inflight_saturated` 属局部告警）；两探针免令牌；看护改为按 `/readyz` 判定（旧后端回退 `/health`），连续 3 次失败先排空预检（等 ready 且 inflight==0，`TASK_CENTER_DRAIN_TIMEOUT` 默认 20s）再重启，失败按 failing/连接错误分型留痕 | /healthz、/readyz、scripts/taskcenter_service.py | test_ops.py |
| A7 / P-04 | risks 新增 `stale_agent`（负责人心跳超 TTL/未登记/从未心跳且任务 started/blocked 占卡；danger、`reapable:true`）与 `overdue`（`due_at` 或 `started_at+sla_hours` 过期）；只披露不自动回收；`POST /tasks/{id}/reap`（owner；在线负责人需 `force:true`；任务回 todo、负责人清空、`reap_count+1`；幂等：已回收再调 `already:true` 不重复写事件；`task.reaped` 留痕）；schema v3 新增 `tasks.reap_count`；`taskctl reap` | summary.risks、/reap | test_reap_risks.py |
| B1 / P-26 | `redaction` 模块：事件消息与 data（递归）、评论、验收证据、任务说明、`tests.cmd` 入库前按密钥形态掩码为 `***`（PEM 私钥块/带口令 URL/JWT/sk-/gh\*_/github_pat_/xox\*-/AKIA/AIza/Bearer/password=、token=、secret=、api_key= 等），事件 data 记 `redactions` 计数；原文不落库 | 所有写事件接口 | test_redaction.py |
| B3 / P-54 | `tasks.usage` 可选用量（schema v3）：`input_tokens / cached_input_tokens / output_tokens / reasoning_output_tokens / total_tokens`，非负整数，未知省略（不补 0），非法 422 `invalid_usage`；create / PATCH（显式 null 清空）/ progress 均可带；`summary.usage` 汇总已上报/未知任务数、每字段 sum/reported/unknown，`total_tokens` 无上报值时按 input+output 推导并标 `derived`；取消任务不进分母；抽屉用量 chips、进度上报可填 input/output tokens | tasks usage + summary.usage | test_handoff_usage.py |

B2（webhook / 老化通知）仍 `open`：P-27 卡本身建议 V2 不做通知中心与声音，方向（webhook 订阅 vs 浏览器 Notification）待 owner 定。

### 10.3 schema v3 迁移与配置

- `SCHEMA_VERSION = 3`：`tasks.usage TEXT`（可空）、`tasks.reap_count INTEGER DEFAULT 0`、`subtasks.tests TEXT DEFAULT ''`、新表 `idempotency_keys(key, action, task_id, actor, to_status, seq, created_at)`；迁移按列是否存在幂等执行（已在本地 v2 库副本与 W3 生产库上验证）。
- 新配置：`TASK_CENTER_READYZ_MAX_INFLIGHT`（默认 64）、`TASK_CENTER_READYZ_DB_TIMEOUT`（默认 0.35s）；版本号 2.0.0 → **2.1.0**。
- CLI 新增：`taskctl handoff / reap / ready`；`comment --ruling`；`ac-done --test-cmd --test-exit`；`progress --usage k=v,…`；transition 系列 `--expected-version / --idempotency-key`。

### 10.4 验证与部署

- 后端 **66 passed**（新增 test_evidence_ruling / test_handoff_usage / test_reap_risks / test_ops / test_redaction / test_idempotency；test_api 按证据门更新；test_improvements 按目录新状态更新）；`pnpm typecheck` / `build` 通过（入口 `index-qMC-djxS.js`）。
- 本机冒烟（SMOKE-1）：幂等重放、progress 带 usage、AC 无证据提交被 409 拦、ruling 事件、handoff 离线告警、reap 幂等、usage 汇总与 derived 全部符合预期。
- W3 部署与公网验证见 `docs/03-W3部署与网关接入记录.md` §10；生产任务 T-001/T-002 已 `done`（事件 68~75）。

### 10.5 待办

- A4 剩余：身份边界（网关把认证身份写入 X-Actor 并丢弃客户端自报值，或执行体独立短令牌）——涉及网关改造，待 owner 拍板。
- B2 方向待定；A3 口径 ① 如需切换再评估。
- 正式流程（卡片 verified → adopted、meta/catalog.json 记 D-xx）仍未走，`process.formal_upgrade_pending = true`。

## 11. V2 任务中枢对齐：hub sync 双向增量同步（2026-12-27 10:30 更新，版本 2.2.0）

### 11.1 背景与口径

此前任务中心与 V2 任务中枢（`hub_gateway /api/v1/*`，W3 `C:/rhgc/hub/tasks/tasks.db`，**schema v2**：20 条任务 / 74 事件 / 6 验收记录）**并行运行**，两套数据各自演化（任务中心 21 条：14 条导入 + T-001~T-007 改进点任务；中枢 20 条含 6 条历史补录）。本轮按 owner 拍板的「数据对齐中枢」落地 **hub sync**：

- **V2 任务中枢是 V2 执行线的运行态权威**；任务中心保留主线/里程碑/验收项/改进点等增强视图，通过双向增量同步与中枢保持同一份数据。
- 枢纽 → 任务中心（拉取 `GET /api/v1/export`，`X-Hub-Token` 或 Basic）：新任务本地建档（`source=v2-sync`）、中枢较新则回填字段并记 `task.synced`、中枢事件按 `hub_event_id` 幂等导入、验收记录写 `task.acceptance`。
- 任务中心 → 中枢（`POST/PATCH /api/v1/tasks`，`key=任务编号`，`X-Actor=hub_sync_actor`）：本地新建建档（`batch=taskcenter`、`meta.taskcenter` 标来源）；本地较新则只把**差异字段** PATCH 给中枢并带上次见过的 hub version 做乐观锁。改进点任务 **T-001~T-007** 由此进入中枢。
- 冲突与拒绝：比较两侧 `updated_at`（秒级，容差 1s）；本地新则推送；中枢新则回拉；推送被拒（`version_conflict`、中枢状态机不允许如 accepted→started 重开等）→ **以中枢为准**回拉并记 warning。
- 防回声：推送后取该任务中枢最大事件 id 记录为回声窗口（`hub_links.echo_ranges`），窗口内中枢事件只登记 seen、不回灌本地时间线，避免本地流转在时间线上出现中枢回声重复条目。中枢写验收记录附带的 note 事件（`meta.acceptance_id`）也跳过（由 `task.acceptance` 表达）。

### 11.2 字段映射（wire）

| 任务中心 | V2 中枢（schema v2） | 说明 |
|---|---|---|
| `id` | `key` | 1:1（任务编号即中枢 key，如 `T-001`、`M1-03`） |
| `title` | `title` | 截断 200 字（与中枢上限一致） |
| `description` | `spec` | 截断 4000 字 |
| `status` | `status` | 同 8 状态；本地状态机是中枢允许集的子集（例外：owner 重开 accepted→started 会被中枢拒绝，以中枢为准） |
| `assignee` | `owner` | 空串 ↔ null |
| `reviewer` | `reviewer` | 同上 |
| `priority` | `priority` | 中枢 1..5 ↔ 本地 P0..P3：中枢 1→P1、2→P2、3→P3、4/5→P3、0→P0；本地 P0→1、P1→1、P2→2、P3→3（**P0 在中枢侧记为 1，属有损**） |
| `due_at` | `due` | 截断 32 字 |
| `tags` | `tags` | 列表 ↔ 逗号串（≤200 字） |
| `write_scope` / `depends_on` | 同名字段 | 列表 ↔ 列表 |
| `base_commit` | `base_commit` | 截断 64 字 |
| 里程碑/主线/验收项/usage/reap_count | — | 任务中心独有（不动中枢） |
| — | `batch / slot / round / meta` | 新建时：`batch=taskcenter`，`meta.taskcenter={id, category, milestone_id, source, created_by, sync_version}` |
| 中枢 `acceptances` | `task.acceptance` 事件 | 验收记录 `{id, reviewer, verdict, summary, patch_sha256, manifest_sha256, meta}` 单向导入（验收结论权威在中枢/复核，任务中心不回写） |

### 11.3 状态表（schema v4）与配置

- `SCHEMA_VERSION = 4`，新增表：`hub_links(task_id PK, hub_id, hub_version, hub_updated_at, pushed_version, echo_ranges, last_sync_at)`、`hub_seen_events(hub_event_id PK, task_id, synced_at)`、`hub_seen_acceptances(hub_acceptance_id PK, task_id, synced_at)`；上次同步摘要存 `meta['hub_sync_last']`。全部为新增表/列（对 v3 库自动 `CREATE IF NOT EXISTS`，无需手工迁移）。
- 配置（env 优先，其次 `data/hub_sync.json`，文件含令牌不入库）：`TASK_CENTER_HUB_URL`（如 `http://127.0.0.1:8000`）、`TASK_CENTER_HUB_TOKEN`（`X-Hub-Token`，W3 用 ingest 令牌）、`TASK_CENTER_HUB_BASIC`（可选 `user:pass`）、`TASK_CENTER_HUB_ACTOR`（默认 `W1`）、`TASK_CENTER_HUB_SYNC_INTERVAL`（默认 0=不周期；W3 设 300s）。`data/hub_sync.json` 键：`url / token / basic / actor / interval_s`。
- 触发：① 应用内后台循环（`interval_s`>0，启动后每 300s）；② 写操作成功后 1.5s 防抖触发（`POST/PATCH/PUT/DELETE` 且 2xx，排除 `/hub/sync` 自身）；③ 手动 `POST /api/v1/hub/sync`（仅 owner）与 `taskctl sync-hub`；④ `GET /api/v1/hub/sync` 看状态（不暴露令牌）。
- 事件标签：`task.synced`（中枢同步，状态变化时带 from/to，抽屉显示状态胶囊）、`task.acceptance`（验收记录（V2 中枢））。已落 `domain.EVENT_LABELS`、`docs`、接口指南页与抽屉颜色。
- CLI：`taskctl sync-hub [--status] [--actor] [--json]`。
- 旧导入基线：`meta['v2_import_at']`（13:51 导入时刻）之前的中枢事件视为已导入（只登记 seen 不重复写），之后的事件才导入；首次创建的中枢新任务不受基线限制（全量导入其历史事件）。
- 边界/限制：中枢 export 事件上限 5000（`limit_events`，当前 74 条远低于上限）；`P0` 有损；任务中心独有的验收项/证据/usage 不回写中枢；若推送后取回声水位失败（网络抖动），该次回声事件可能在下轮被当作新事件导入一次（罕见，已在文档注明）；单进程单 worker。

### 11.4 首次生产对齐结果（2026-12-27 10:31，W3）

- 对齐前：中枢 20 条（含 M1-01/M1-02/M2-01/M2-02/M3-01/M3-02 六条历史补录），任务中心 21 条（14 导入 + T-001~T-007 改进点任务）。
- 第一次 `POST /api/v1/hub/sync`（actor W1）：`pulled.created=6`（M1-01、M1-02、M2-01、M2-02、M3-01、M3-02，`source=v2-sync`）、`pulled.updated=8`（M2-04、M3-03、M4-01、M5-01、M6-01、W2-REV-M1/2/3-01：回填 reviewer/base_commit/tags 等 + `task.synced`）、`pulled.events=29`、`pulled.acceptances=6`；`pushed.created=7`（T-001~T-007，中枢 `batch=taskcenter`）；`warnings=[]`；`local_tasks=27, hub_tasks=27, links=27`。
- 第二次同步：`pulled` 全 0、`pushed` 全 0（幂等）；T-001 本地时间线未出现中枢回声条目。
- 双端摘要一致：`total 27`（todo 5 / started 3 / blocked 1 / review 2 / done 15 / cancelled 1）；中枢 `T-001` 为 `done`、`priority 1`、`batch taskcenter`、`tags improvement,A3`、`meta.taskcenter` 完整。
- 改进点页：`linked` 2→7（A3→T-001、A4→T-003、A5→T-004、A6→T-005、A7→T-006、B1→T-007、B3→T-002；T-001/T-002 done，其余 todo）。
- 只读干跑（临时空库 + 真实中枢）：20 任务 / 74 事件 / 6 验收全量拉取、0 推送、0 告警，二次幂等。
- 测试：新增 `backend/tests/test_hub_sync.py` 6 项（拉取建档与字段映射/事件与验收去重/基线跳过/回声抑制、本地新建与差异推送、拒绝与版本冲突以中枢为准、接口权限与状态、未配置 409、`hub_sync.json` 读取与 env 覆盖）；全量 **72 passed**。前端 `pnpm typecheck` / `build` 通过（入口 `index-BWIappbx.js`）。

### 11.5 回退

- 代码回退：回退本模块相关提交并重启后端（`hub_links` 等表可保留，旧版代码不读它们，无副作用）。
- 中枢侧：本轮向中枢写入了 `T-001~T-007` 7 条 `batch=taskcenter` 的任务；如需撤销可在中枢逐条 `cancelled` 或保留（与任务中心继续对齐时可保留）；中枢原有 20 条仅被 PATCH 更新过的字段保持为写入值，未提供批量回滚工具（可依据 `task_events` 流水人工回滚）。
- 其它细节、部署记录与公网验证见 `docs/03-W3部署与网关接入记录.md` §11。
