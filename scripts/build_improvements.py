"""生成「AI 知识改进点」目录：把 meta/patterns 模式卡与人工整理的改进点合并为 improvements.json。

用法（在 projects/task-center 下）：
  python scripts/build_improvements.py            # 读取 V2 仓 meta/patterns，写入 backend/taskcenter/improvements.json
  python scripts/build_improvements.py --check    # 只比较是否与已生成文件一致（不一致退出码 1）

数据来源：
- 人工整理：下面 PICKS / ALIGNED / USAGE（来自 2026-12-26 对 106 个参考项目、84 张模式卡的核对结论）。
- 卡片元信息：从 meta/patterns/P-*.md 头部解析（状态、主题、V2 落点、主参照、状态说明、文件名），
  生成后随后端一起发布；W3 上没有 meta/ 目录也能展示。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve()
V2_ROOT = HERE.parents[3]
DEFAULT_PATTERNS = V2_ROOT / "meta" / "patterns"
DEFAULT_OUT = HERE.parents[1] / "backend" / "taskcenter" / "improvements.json"

# ---------------------------------------------------------------------------
# 人工整理的改进点（保留原文口径；原文出处见 docs/README.md §9 与对话记录）
# ---------------------------------------------------------------------------
IMPLEMENTED_A1 = {
    "at": "2026-12-26",
    "summary": (
        "EventBroker 改为每订阅者有界队列（TASK_CENTER_SSE_CAPACITY，默认 1000）；队列满时移出广播集合并清空积压，"
        "只下发 event: overflow(seq/capacity/reason=subscriber_overflow) 后断开该流；一条事件只编码一次（EventBroker.encode_event）"
        "再扇出到所有订阅者；/stream 支持 Last-Event-ID（或 ?last_event_id=）有界回放（TASK_CENTER_SSE_REPLAY_LIMIT，默认 500），"
        "积压超限时下发 overflow(reason=replay_truncated)；响应头补 X-Content-Type-Options: nosniff；"
        "前端 store 收到 overflow 事件后自动全量刷新。"
    ),
    "api": [
        "GET /api/v1/stream（Last-Event-ID / ?last_event_id=）",
        "GET /api/v1/health（新增 sse_capacity / sse_overflow_total / sse_replay_limit）",
    ],
    "tests": "backend/tests/test_realtime.py（broker 有界队列与溢出、Last-Event-ID 回放、回放截断 overflow）",
}

IMPLEMENTED_A3 = {
    "at": "2026-12-26",
    "summary": (
        "口径采用 ②（保留执行体/负责人可勾选验收项，不改勾选归属）：submit 增加证据门——任何已完成的验收项没有 evidence 即 "
        "409 evidence_missing（detail.missing 列出缺证据项）；验收项完成可带 tests:{cmd, exit_code}，退出码非 0 返回 409 tests_failed "
        "（失败不记账），tests 写入 subtasks.tests 并进完成事件；评论支持 kind=ruling（事件 task.ruling，独立标签「裁定（Ruling）」）。"
    ),
    "api": [
        "POST /api/v1/tasks/{id}/transition（409 evidence_missing）",
        "POST /api/v1/subtasks/{sid}/complete（tests:{cmd, exit_code}；409 tests_failed）",
        "POST /api/v1/tasks/{id}/comment（kind=comment|ruling；task.ruling 事件）",
    ],
    "tests": "backend/tests/test_evidence_ruling.py（证据门、tests 记账与失败拒绝、裁定评论与事件标签）",
}

IMPLEMENTED_A4 = {
    "at": "2026-12-26",
    "summary": (
        "transition 支持 expected_version 乐观锁（与当前 version 不符 409 version_conflict，detail 给 expected/actual）与 "
        "idempotency_key 幂等键（idempotency_keys 表：同 key 同动作重放直接返回当前结果并标 idempotent_replay=true，不重复写事件、不再推进版本；"
        "同 key 用于其他任务/动作 409 idempotency_conflict；幂等判断先于乐观锁）。schema v3 新增 idempotency_keys 表。"
        "未做部分：身份边界（网关把认证身份写入 X-Actor 并丢弃客户端自报值，或给每个执行体发独立短令牌）涉及网关改造，待 owner 拍板。"
    ),
    "api": [
        "POST /api/v1/tasks/{id}/transition（expected_version / idempotency_key）",
        "schema v3：idempotency_keys 表",
        "taskctl start/accept/…（--expected-version / --idempotency-key）",
    ],
    "tests": "backend/tests/test_idempotency.py（乐观锁 409、幂等重放、幂等冲突、幂等优先于乐观锁）",
}

IMPLEMENTED_A5 = {
    "at": "2026-12-26",
    "summary": (
        "新增 POST /api/v1/tasks/{id}/handoff（body {to, reason, note?}）：仅当前负责人或主控可转交，终态 / 未指派 / 转给当前负责人返回 409；"
        "写入显式事件 task.handed_off（data: from/to/reason/note/by/target_online/target_role/target_last_heartbeat_at），"
        "接手执行体离线时响应带 warnings:[\"target_offline\"]（不阻止）；抽屉新增「转交」按钮与「交接记录」独立区块；taskctl handoff。"
    ),
    "api": [
        "POST /api/v1/tasks/{id}/handoff（warnings:[target_offline]）",
        "事件 task.handed_off（交接记录区块）",
        "taskctl handoff <task> --to X --reason Y [--note]",
    ],
    "tests": "backend/tests/test_handoff_usage.py（权限、错误码、离线告警、在线无告警、事件字段）",
}

IMPLEMENTED_A6 = {
    "at": "2026-12-26",
    "summary": (
        "新增顶层存活探针 GET /healthz（不触碰数据库，200 即活）与就绪探针 GET /readyz（BEGIN IMMEDIATE 探测库可写、broker 就绪、"
        "非探针在途请求数 inflight/inflight_peak 与饱和阈值；未就绪返回 503 + {ready:false, coreReady, failing:[…]}，"
        "核心失败 failing 含 db_writable / broker，局部告警 failing 含 inflight_saturated 时 coreReady 仍可为 true）；两探针无需令牌。"
        "看护 scripts/taskcenter_service.py 改为按 /readyz 判定（旧后端回退 /api/v1/health），连续 3 次失败后先做排空预检"
        "（等 ready 且 inflight==0，最长 TASK_CENTER_DRAIN_TIMEOUT 秒，默认 20s），并按 failing / 连接错误分型写 logs/service.log。"
        "配置新增 TASK_CENTER_READYZ_MAX_INFLIGHT（默认 64）、TASK_CENTER_READYZ_DB_TIMEOUT（默认 0.35s）。"
    ),
    "api": [
        "GET /healthz（顶层，无令牌）",
        "GET /readyz（顶层，无令牌；200 / 503 + failing）",
        "scripts/taskcenter_service.py（/readyz 探活 + 排空预检）",
    ],
    "tests": "backend/tests/test_ops.py（探针 200、写锁占用 503 + failing=[db_writable]、探针免令牌）",
}

IMPLEMENTED_A7 = {
    "at": "2026-12-26",
    "summary": (
        "summary.risks 新增 stale_agent（负责人心跳超过 TTL 或未登记 / 从未心跳，且任务处于 started/blocked 占卡；level danger、reapable:true）"
        "与 overdue（due_at 到期，或未设 due_at 时按 started_at + sla_hours；含 due_at/due_source）；两类风险只披露、不自动回收。"
        "新增 POST /api/v1/tasks/{id}/reap（仅 owner）：释放离线负责人的占卡——任务回 todo、assignee / started_at / last_progress_at 清空、"
        "reap_count+1、blocked_reason 清空，写 task.reaped 事件；负责人仍在线需 force=true；幂等（已回收过再调返回 already:true，不重复写事件）；"
        "schema v3 新增 tasks.reap_count。抽屉新增「回收」按钮，taskctl reap。"
    ),
    "api": [
        "GET /api/v1/summary（risks：stale_agent / overdue）",
        "POST /api/v1/tasks/{id}/reap（幂等；409 not_reapable / assignee_online）",
        "taskctl reap <task> [--reason] [--force]",
    ],
    "tests": "backend/tests/test_reap_risks.py（stale_agent/overdue 风险、权限、在线 force、幂等与留痕）",
}

IMPLEMENTED_B1 = {
    "at": "2026-12-26",
    "summary": (
        "新增 redaction 模块（P-26）：事件消息与 data（递归）、评论、验收证据、任务说明、tests.cmd 入库前按密钥形态掩码为 ***——"
        "PEM 私钥块 / 带口令 URL / JWT / sk- 前缀 / gh*_ / github_pat_ / xox*- / AKIA / AIza / Bearer / password=、token=、secret=、api_key= 等赋值；"
        "事件 data 记 redactions 计数；原文不落库（无受控存储），普通文本与 file:line 证据不误伤。"
    ),
    "api": [
        "所有写事件接口（comment / transition / subtask complete / task description）",
        "GET /api/v1/events 与 /stream 下发内容已脱敏",
    ],
    "tests": "backend/tests/test_redaction.py（模式单测、嵌套 data、评论/证据/说明脱敏、事件接口无原文）",
}

IMPLEMENTED_B3 = {
    "at": "2026-12-26",
    "summary": (
        "tasks 新增可选 usage（JSON，schema v3 迁移）；字段 input_tokens / cached_input_tokens / output_tokens / reasoning_output_tokens / "
        "total_tokens，非负整数，未知字段省略（不补 0），非法值 422 invalid_usage；POST /tasks、PATCH /tasks（显式 null 清空）、"
        "POST /tasks/{id}/progress 均可携带；任务节点返回 usage（未上报为 null）；summary.usage 汇总已上报/未知任务数、每字段 sum/reported/unknown，"
        "total_tokens 优先用上报值、否则按 input+output 推导并标 derived（取消的任务不进分母）；抽屉显示用量 chips，进度上报可填 input/output tokens。"
    ),
    "api": [
        "POST /api/v1/tasks、PATCH /api/v1/tasks/{id}、POST /api/v1/tasks/{id}/progress（usage）",
        "GET /api/v1/summary（usage：tasks_reported / tasks_unknown / fields{sum,reported,unknown,derived}）",
        "taskctl progress --usage input_tokens=…,output_tokens=…",
    ],
    "tests": "backend/tests/test_handoff_usage.py（用量可选/未知不补 0、汇总与 derived、非法拒绝、PATCH 清空、progress 附带）",
}

IMPLEMENTED_A2 = {
    "at": "2026-12-26",
    "summary": (
        "新增 GET /api/v1/next?agent=（服务端确定性排序：优先级 P0→P3 → 依赖数（少优先）→ 编号），返回 next 与候选清单，"
        "候选附并行资格 parallel（写范围非空 + 无未完成依赖 + 不与在制任务写范围重叠）与 scope_conflicts；"
        "work 接口附 next / next_rule 与 hints.next；taskctl next 可读；"
        "创建/更新任务时校验同里程碑内 todo/started 任务写范围重叠（路径段前缀、大小写与斜杠归一），冲突返回 409 scope_conflict（导入通道除外）。"
    ),
    "api": [
        "GET /api/v1/next?agent=<id>",
        "GET /api/v1/agents/{id}/work（新增 next / next_rule）",
        "POST /api/v1/tasks、PATCH /api/v1/tasks/{id}（409 scope_conflict）",
        "taskctl next [--agent] [--all]",
    ],
    "tests": "backend/tests/test_next_scope.py（5 项：确定性排序、优先级→依赖数、并行资格、创建/更新门、取消后释放）",
}

PICKS: list[dict] = [
    {
        "id": "A1",
        "group": "high",
        "priority": "P0",
        "status": "implemented",
        "category": "tool",
        "title": "事件订阅与 SSE：有界队列、溢出显式断开、Last-Event-ID 续传",
        "cards": ["P-68"],
        "approach": "每个订阅者使用有界队列，队列满时显式断开并报溢出；事件只编码一次后分发给所有订阅者；用 Last-Event-ID 续传；响应头补齐 nosniff",
        "current": "EventBroker.publish 队列满时静默丢弃最旧事件；每个连接分别 json.dumps 编码；没有处理 Last-Event-ID（断线重连后不补发断线期间漏掉的事件，只会重新收到 hello）",
        "suggestion": "队列满时向该订阅者发送 event: overflow（带当前 seq）并断开，客户端收到后全量刷新；在入队前完成一次序列化；重连时先按 Last-Event-ID 调用 /events?after_seq= 补发，再接入实时流（接口已有，只差没有接通）",
        "implemented": IMPLEMENTED_A1,
    },
    {
        "id": "A2",
        "group": "high",
        "priority": "P0",
        "status": "implemented",
        "category": "tool",
        "title": "任务拆解与可执行队列：确定性 next 选择 + 写范围并行门",
        "cards": ["P-37"],
        "approach": "「下一任务」是确定性选择（优先级 → 依赖数 → 编号），不是靠模型凭感觉决定；允许并行（[P]）必须同时满足「写范围非空 + 无未完成依赖」",
        "current": "有 depends_on 防环和 work 收件箱，但无 next 选择；write_scope 只保存不校验冲突",
        "suggestion": "增加 GET /api/v1/next?agent=（服务端排序）和 taskctl next；创建/更新时检查与同里程碑内 started/todo 任务写范围重叠并判定并行资格（409 scope_conflict）",
        "implemented": IMPLEMENTED_A2,
    },
    {
        "id": "A3",
        "group": "high",
        "priority": "P0",
        "status": "implemented",
        "category": "tool",
        "title": "执行账本与只读检查单：验收项归属、证据门与 Ruling",
        "cards": ["P-77", "P-19"],
        "approach": "验收项勾选归评审者，执行体不得自行勾满；失败不记账（完成必须带可判定的证据与测试退出码）；偏离计划要留 Ruling",
        "current": "subtask.complete 允许 assignee 自己勾选（_require_assignee_or_owner）；submit 只校验「全部完成」，不校验证据",
        "suggestion": "执行体只提交证据（记为「自述完成」），accept 时由 reviewer 确认 done_by ≠ reviewer 的项；无证据不得 submit（409 evidence_missing）；完成事件带 tests:{cmd,exit_code}；评论支持 ruling 类型",
        "decision": "口径采用 ②：保留执行体/负责人可勾选，submit 增加证据门（无证据 409 evidence_missing）；勾选归属不改。选项 ①（验收项只归评审者、accept 时确认）未实施。",
        "implemented": IMPLEMENTED_A3,
        "tasks": ["T-001"],
    },
    {
        "id": "A4",
        "group": "high",
        "priority": "P1",
        "status": "adopted",
        "category": "meta",
        "title": "审批是暂停不是失败：乐观锁 / 幂等键与身份边界",
        "cards": ["P-15"],
        "approach": "审批/退回不是终态，恢复要带原上下文与边界；幂等键防止重复提交；审批不等于授权（身份必须是认证得来的）",
        "current": "review 已可 rework/退回，方向对；但 transition 无 expected_version/幂等键，重试语义弱；X-Actor 是客户端自报，网关 Basic 只证明「能进网关」",
        "suggestion": "请求体加 expected_version（乐观锁）或 idempotency_key 唯一索引；网关把认证身份写入 X-Actor 并丢弃客户端自带的值，或给每个执行体发独立短令牌",
        "decision": "乐观锁与幂等键已落地；剩余「身份边界」（网关写认证身份并丢弃客户端 X-Actor，或执行体独立短令牌）涉及网关改造，待 owner 拍板。",
        "implemented": IMPLEMENTED_A4,
    },
    {
        "id": "A5",
        "group": "high",
        "priority": "P1",
        "status": "implemented",
        "category": "tool",
        "title": "Handoff 控制权转移：显式事件与可达性",
        "cards": ["P-60"],
        "approach": "转移是一次显式事件，要记录 from→to、原因、目标可达性；转移失败不影响原方继续处理",
        "current": "改派只写一条 task.updated（fields 含 assignee），没有交接历史，也不管接手人是否在线",
        "suggestion": "增加 task.handed_off {from,to,reason,by} 事件和抽屉独立时间线；接手执行体离线时响应带 warning（不阻止）",
        "implemented": IMPLEMENTED_A5,
    },
    {
        "id": "A6",
        "group": "high",
        "priority": "P1",
        "status": "implemented",
        "category": "tool",
        "title": "安全重启与双探针：/healthz 与 /readyz、排空预检",
        "cards": ["P-84"],
        "approach": "存活（liveness）与就绪（readiness）分开；/readyz 用 503 + {ready:false, coreReady:true, failing:[...]} 表达「核心就绪、局部告警」；重启前做活动工作排空预检，失败按原因分型",
        "current": "仅有 /health；看护 taskcenter_service.py 每 10 秒探活、连续 3 次失败就强制重启（可能打断在途写）",
        "suggestion": "增加 /healthz 与 /readyz（库可写、broker 就绪、在途请求数）；看护按 readyz 判定，并等 SQLite 写锁空闲再重启",
        "implemented": IMPLEMENTED_A6,
    },
    {
        "id": "A7",
        "group": "high",
        "priority": "P2",
        "status": "implemented",
        "category": "tool",
        "title": "掉线占卡只披露不自动回收：stale / overdue 风险与显式 reap",
        "cards": ["P-04"],
        "approach": "过期/掉线任务进入 stale 列表只做可见性，回收必须显式 reap（幂等、留痕）",
        "current": "任务无租约；stale 按「4 小时无进展」算，不看执行体是否在线；无 overdue 类风险（due_at / sla_hours 存了不用）",
        "suggestion": "增加 stale（执行体心跳超过 TTL 且任务 started）与 overdue（超过 due_at / sla）两类风险，并增加显式 reap 动作由 owner 触发",
        "implemented": IMPLEMENTED_A7,
    },
    {
        "id": "B1",
        "group": "low",
        "priority": "P3",
        "status": "implemented",
        "category": "tool",
        "title": "敏感信息脱敏：事件 / 评论 / 证据的密钥形态掩码",
        "cards": ["P-26"],
        "approach": "对事件、评论、证据做密钥形态掩码（公网可见）",
        "current": "事件流水、评论与证据原文入库，并经公网网关原样下发到浏览器",
        "suggestion": "入库/推送前按密钥形态（sk-、token=、password= 等）做掩码，原文另做受控存储",
        "implemented": IMPLEMENTED_B1,
    },
    {
        "id": "B2",
        "group": "low",
        "priority": "P3",
        "status": "open",
        "category": "tool",
        "title": "待办老化提醒：待验收老化 / 阻塞 / 超期走通知或 webhook",
        "cards": ["P-27"],
        "approach": "待验收老化、阻塞、超期走浏览器通知或 webhook",
        "current": "summary.risks 已计算 blocked / stale / review_aging（A7 后又增 stale_agent / overdue），但只在页面展示，无主动通知",
        "suggestion": "增加 webhook 订阅（任务进入风险清单时推送），或前端 Notification 提示。（P-27 卡同时建议 V2 不做通知中心与声音，需 owner 定方向）",
    },
    {
        "id": "B3",
        "group": "low",
        "priority": "P3",
        "status": "implemented",
        "category": "tool",
        "title": "用量口径：任务可选 usage 字段，未知不补 0",
        "cards": ["P-54"],
        "approach": "任务可选 usage 字段，未知不补 0",
        "current": "任务模型无 usage 字段，执行体上报不含 token / 成本",
        "suggestion": "tasks 增加可选 usage(JSON)，PATCH / progress 可附带；未上报保持 null，不进汇总分母",
        "implemented": IMPLEMENTED_B3,
        "tasks": ["T-002"],
    },
]

ALIGNED: list[dict] = [
    {
        "key": "state-machine",
        "title": "状态值与状态机",
        "detail": "8 个状态值、迁移动词与 V2 hub 一致；依赖防环、验收项全完成才能 submit、终态锁定。",
    },
    {
        "key": "events",
        "title": "append-only 事件流水",
        "detail": "append-only 事件流水 + 全局 seq 作为增量游标（/events?after_seq= 与 SSE id: 行同口径）。",
    },
    {
        "key": "sse-base",
        "title": "SSE 基础约定",
        "detail": "首包 hello、15 秒 : ping、Cache-Control: no-transform、X-Accel-Buffering: no；nosniff 已随 A1 补齐。",
    },
    {
        "key": "roles",
        "title": "角色分离",
        "detail": "owner / reviewer / executor 三角色 + X-Actor 标识；reviewer 只能做验收类动作，executor 只能操作自己负责的任务。",
    },
    {
        "key": "agents",
        "title": "执行体心跳与写串行",
        "detail": "执行体心跳与离线收件箱（work 接口）、WAL + BEGIN IMMEDIATE 写串行，与卡片方向一致。",
    },
]

USAGE: list[str] = [
    "卡片都在 meta/patterns/P-xx-*.md；速看 meta/patterns/00-能力图谱.md、管理台 /patterns 页，或 python scripts/pattern_index.py --query \"…\"。",
    "第二批（2026-12-26 晚）：A3（T-001，口径 ② 证据门 + tests + Ruling）、B3（T-002，usage 与未知不补 0）、A5（handoff）、A6（/healthz /readyz + 看护排空）、A7（stale_agent / overdue + 显式 reap）、B1（密钥形态脱敏）已落地，共 8 条 implemented；A4 已落地乐观锁与幂等键（adopted，身份边界待 owner 拍板）；B2（webhook / 老化通知）仍 open。",
    "落代码后按 V2 流程应把这些卡从 verified 升为 adopted、在 meta/catalog.json 记 D-xx 并补测试；这一步需 owner 确认是否走正式流程。",
]

PROCESS: dict = {
    "formal_upgrade_pending": True,
    "note": "A1、A2、A3、A5、A6、A7、B1、B3 已在任务中心落地（8 条 implemented），A4 部分落地（乐观锁 / 幂等键；身份边界待拍板，状态 adopted）；B2 仍 open。仍按「任务中心的局部改动」处理：meta/patterns 卡片状态未改（仍是 verified）、未写 D-xx。待 owner 确认后再走 V2 正式流程升级为 adopted。",
}

# ---------------------------------------------------------------------------
# 卡片解析
# ---------------------------------------------------------------------------
_LINE = lambda tpl: re.compile(tpl, re.M)


def parse_card(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")

    def grab(pattern: str) -> str:
        m = _LINE(pattern).search(text)
        return m.group(1).strip() if m else ""

    head = grab(r"^# 模式卡 (P-\d+) [·:：]?\s*(.+)$")
    no_m = re.search(r"(P-\d+)", path.name)
    no = no_m.group(1) if no_m else ""
    title = grab(r"^# 模式卡 P-\d+ [·:：]\s*(.+)$")
    return {
        "no": no,
        "title": title or head,
        "card_status": grab(r"^- \*\*状态\*\*：(.+)$"),
        "gap_note": grab(r"^- \*\*状态说明\*\*：(.+)$"),
        "theme": grab(r"^- \*\*主题\*\*：(.+)$"),
        "v2_landing": grab(r"^- \*\*V2 落点\*\*：(.+)$"),
        "primary_refs": grab(r"^- \*\*主参照\*\*：(.+)$"),
        "review_level": grab(r"^- \*\*复核级别\*\*：(.+)$"),
        "file": f"meta/patterns/{path.name}",
    }


def load_cards(patterns_dir: Path) -> dict[str, dict]:
    cards: dict[str, dict] = {}
    for p in sorted(patterns_dir.glob("P-*.md")):
        c = parse_card(p)
        if c["no"]:
            cards[c["no"]] = c
    return cards


def build(patterns_dir: Path) -> dict:
    cards = load_cards(patterns_dir)
    missing: list[str] = []
    items: list[dict] = []
    for it in PICKS:
        metas = []
        for no in it.get("cards", []):
            meta = cards.get(no)
            if meta is None:
                missing.append(no)
                meta = {"no": no, "title": "(卡片未找到)", "card_status": "unknown", "gap_note": "", "theme": "", "v2_landing": "", "primary_refs": "", "review_level": "", "file": ""}
            metas.append(meta)
        items.append({**it, "card_meta": metas})
    used = sorted({no for it in PICKS for no in it.get("cards", [])})
    catalog = {
        "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z"),
        "source": {
            "patterns_dir": "meta/patterns",
            "cards_total": len(cards),
            "cards_adopted": sum(1 for c in cards.values() if c["card_status"] == "adopted"),
            "cards_verified": sum(1 for c in cards.values() if c["card_status"] == "verified"),
            "cards_used": len(used),
            "cards_used_list": used,
            "atlas": "meta/patterns/00-能力图谱.md",
            "generator": "projects/task-center/scripts/build_improvements.py",
        },
        "items": items,
        "aligned": ALIGNED,
        "usage": USAGE,
        "process": PROCESS,
    }
    if missing:
        catalog["source"]["missing_cards"] = missing
    return catalog


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成任务中心「AI 知识改进点」目录 improvements.json")
    ap.add_argument("--patterns", default=str(DEFAULT_PATTERNS), help="meta/patterns 目录")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出 JSON 路径")
    ap.add_argument("--check", action="store_true", help="只校验输出是否已是最新（不一致退出码 1）")
    args = ap.parse_args(argv)
    catalog = build(Path(args.patterns))
    out = Path(args.out)
    if args.check:
        if not out.is_file():
            print("缺少 improvements.json，请先运行生成")
            return 1
        snap = json.loads(out.read_text(encoding="utf-8"))
        a = {k: v for k, v in catalog.items() if k != "generated_at"}
        b = {k: v for k, v in snap.items() if k != "generated_at"}
        if a != b:
            print("improvements.json 与 meta/patterns 不一致，请重新生成")
            return 1
        print("improvements.json 已是最新")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = catalog["source"]
    print(f"写入 {out}：改进点 {len(catalog['items'])} 条（引用卡片 {s['cards_used']} 张 / 卡片总数 {s['cards_total']}：adopted {s['cards_adopted']}、verified {s['cards_verified']}）")
    if catalog["source"].get("missing_cards"):
        print("警告：以下卡片未找到：", ", ".join(catalog["source"]["missing_cards"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
