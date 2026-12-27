<script setup lang="ts">
import { computed } from "vue";
import { ElMessage } from "element-plus";
import { CopyDocument, Connection, Key, Link, Promotion } from "@element-plus/icons-vue";
import StateTag from "../components/StateTag.vue";
import { apiRoot, appRoot } from "../api";
import { useTaskStore } from "../stores/task";

const store = useTaskStore();

const origin = appRoot();
const baseUrl = apiRoot();
const tokenNote = "若服务端设置了 TASK_CENTER_TOKEN，请求头带 X-TC-Token: <token>（或 Authorization: Bearer <token>；SSE 用 ?token=）。经 V2 网关访问时外层另需网关登录态。";

const quickCurl = `BASE=${baseUrl}

# 1) 心跳 + 声明当前任务
curl -s -X POST "$BASE/agents/mavis-2/heartbeat" -H "X-Actor: mavis-2" -H "Content-Type: application/json" \\
  -d '{"status":"busy","current_task_id":"M2-04","note":"开始收口"}'

# 2) 执行体自助取活（当前 / 就绪 / 等待依赖）
curl -s "$BASE/agents/mavis-2/work"

# 3) 开工
curl -s -X POST "$BASE/tasks/M2-04/transition" -H "X-Actor: mavis-2" -H "Content-Type: application/json" \\
  -d '{"to":"started"}'

# 4) 完成验收项并附证据（全部完成后才能提交验收）
curl -s -X POST "$BASE/subtasks/M2-04.AC1/complete" -H "X-Actor: mavis-2" -H "Content-Type: application/json" \\
  -d '{"evidence":"export.py:319-330 审计失败回滚分支"}'

# 5) 提交验收
curl -s -X POST "$BASE/tasks/M2-04/transition" -H "X-Actor: mavis-2" -H "Content-Type: application/json" \\
  -d '{"to":"review","note":"report + evidence 已交，请验收"}'

# 6) 验收人 W2 判定（退回则 to=rejected 且必须带 reason）
curl -s -X POST "$BASE/tasks/M2-04/transition" -H "X-Actor: W2" -H "Content-Type: application/json" \\
  -d '{"to":"accepted","note":"复跑通过"}'

# 7) 主控 W1 合入关闭（ref 记 commit SHA）
curl -s -X POST "$BASE/tasks/M2-04/transition" -H "X-Actor: W1" -H "Content-Type: application/json" \\
  -d '{"to":"done","ref":"<commit-sha>"}'`;

const pythonSnippet = `import json, urllib.request

BASE = "${baseUrl}"

def call(method, path, actor, body=None, token=""):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json", "X-Actor": actor}
    if token:
        headers["X-TC-Token"] = token
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))

# 执行体典型循环
call("POST", "/agents/mavis-2/heartbeat", "mavis-2", {"status": "busy", "current_task_id": "M2-04"})
work = call("GET", "/agents/mavis-2/work", "mavis-2")
for item in work["ready"]:
    task_id = item["task"]["id"]
    call("POST", f"/tasks/{task_id}/transition", "mavis-2", {"to": "started"})
    call("POST", f"/tasks/{task_id}/progress", "mavis-2", {"message": "开始处理"})`;

const cliSnippet = `export TASK_CENTER_URL=${origin}
cd L:/githubworkspace/云匠矩阵-V2.0/projects/task-center/backend

python -m taskcenter.cli work --agent mavis-2
python -m taskcenter.cli start M2-04 --actor mavis-2
python -m taskcenter.cli ac-done M2-04.AC1 --actor mavis-2 --evidence "export.py:319-330"
python -m taskcenter.cli submit M2-04 --actor mavis-2 --note "三件套已交"
python -m taskcenter.cli accept M2-04 --actor W2 --note "复跑通过"
python -m taskcenter.cli done M2-04 --actor W1 --ref <commit-sha>
python -m taskcenter.cli heartbeat --agent mavis-2 --status busy --task M2-04 --note "处理中"`;

const sseSnippet = `# 订阅实时事件流（浏览器用 EventSource；curl 加 -N 关闭缓冲）
curl -N "${baseUrl}/stream"

# 连接后先收到 hello（携带当前最大事件序号 seq），随后每个事件形如：
id: 128
event: task_event
data: {"seq":128,"ts":"2026-12-26T11:20:03+08:00","type":"task.transitioned","entity_type":"task","entity_id":"M2-04","task_id":"M2-04","actor":"mavis-2","from_status":"started","to_status":"review","message":"report + evidence 已交，请验收","data":{"verb":"submit","label":"提交验收"}}

# 断线重连只需带上 Last-Event-ID，或轮询兜底：
curl -s "${baseUrl}/events?after_seq=128&limit=50"`;

interface EndpointRow {
  method: "GET" | "POST" | "PATCH" | "DELETE";
  path: string;
  desc: string;
  perm: string;
}

const endpointGroups: { name: string; rows: EndpointRow[] }[] = [
  {
    name: "读接口（GET）",
    rows: [
      { method: "GET", path: "/health", desc: "健康检查：版本、SSE 订阅数/容量/溢出计数、最新事件序号（/api/v1/health 按设计免令牌）", perm: "公开" },
      { method: "GET", path: "/healthz（顶层）", desc: "存活探针（liveness）：进程可响应即 200，不触碰数据库；路径为 {base}/healthz，无需令牌（P-84）", perm: "公开" },
      { method: "GET", path: "/readyz（顶层）", desc: "就绪探针（readiness）：库可写（BEGIN IMMEDIATE 探测）/ broker / 在途请求数；未就绪 503 + {ready:false, coreReady, failing:[…]}；路径为 {base}/readyz，无需令牌（P-84）", perm: "公开" },
      { method: "GET", path: "/meta", desc: "状态、优先级、状态机迁移表、角色、事件类型", perm: "读" },
      { method: "GET", path: "/tree", desc: "四级任务树（主线→里程碑→任务→验收项），支持 status/assignee/mainline/q", perm: "读" },
      { method: "GET", path: "/summary", desc: "总览指标、任务状态计数、执行体在线数、风险项", perm: "读" },
      { method: "GET", path: "/tasks", desc: "平铺任务列表：status/assignee/mainline/milestone/q/limit/offset", perm: "读" },
      { method: "GET", path: "/tasks/{id}", desc: "任务详情：验收项、前置/被依赖、事件时间线（最近 120 条）", perm: "读" },
      { method: "GET", path: "/tasks/{id}/events", desc: "任务事件时间线（最多 500 条）", perm: "读" },
      { method: "GET", path: "/events?after_seq=&limit=&task_id=", desc: "全局增量事件，既是轮询兜底也是增量游标", perm: "读" },
      { method: "GET", path: "/agents", desc: "执行体清单与在线判定（TTL 内最近心跳）", perm: "读" },
      { method: "GET", path: "/agents/{id}/work", desc: "执行体自助取活：current / ready / waiting（含依赖未满足项），并附确定性排序的 next", perm: "读" },
      { method: "GET", path: "/next", desc: "下一任务：确定性排序（优先级→依赖数→编号）+ 候选清单 + 并行资格 parallel / scope_conflicts；可带 ?agent=", perm: "读" },
      { method: "GET", path: "/improvements", desc: "AI 知识改进点：10 条（优先 A1~A7 + 低优先 B1~B3）及采纳状态、引用模式卡、关联任务；支持 status/group/q", perm: "读" },
      { method: "GET", path: "/improvements/{id}", desc: "单个改进点：卡片元信息（状态/主题/V2 落点/主参照/状态说明）+ 关联任务", perm: "读" },
      { method: "GET", path: "/hub/sync", desc: "V2 任务中枢对齐状态：是否配置（不暴露令牌）、对齐链接数/未链接任务数、上次同步摘要（v2.2.0）", perm: "读" },
      { method: "GET", path: "/stream", desc: "SSE 实时事件流（hello + task_event + 15s 心跳；有界队列溢出下发 event: overflow 并断开；Last-Event-ID 有界回放）", perm: "读（?token=）" },
    ],
  },
  {
    name: "任务与验收项写接口",
    rows: [
      { method: "POST", path: "/improvements/{id}/task", desc: "把改进点转为任务（默认落入 MS-IMPROVE 里程碑；标签带改进点编号，幂等：已关联返回既有任务）", perm: "owner" },
      { method: "POST", path: "/tasks", desc: "新建任务，可同时提交验收项列表；编号留空自动 T-001；写范围与同里程碑 todo/started 任务重叠返回 409 scope_conflict；可带 usage{input_tokens…}", perm: "owner" },
      { method: "PATCH", path: "/tasks/{id}", desc: "修改标题、负责人、验收人、优先级、依赖、写范围、引用、SLA、usage（显式 null 清空用量）", perm: "owner" },
      { method: "POST", path: "/tasks/{id}/transition", desc: "状态流转 {to, note, reason, ref, expected_version?, idempotency_key?}：唯一改状态的入口；版本不符 409 version_conflict；同 key 重放返回原结果（idempotent_replay）", perm: "按动作（见权限矩阵）" },
      { method: "POST", path: "/tasks/{id}/progress", desc: "上报进度 {percent?, message, usage?}；有验收项时 percent 由完成比例自动计算；usage 可只带部分字段", perm: "owner / 负责人" },
      { method: "POST", path: "/tasks/{id}/comment", desc: "追加评论 {message, kind?}；kind=comment 普通评论、kind=ruling 裁定（事件 task.ruling，P-77）", perm: "任一已登记身份" },
      { method: "POST", path: "/tasks/{id}/handoff", desc: "控制权转移 {to, reason, note?}：写 task.handed_off 事件（from→to/原因/目标可达性）；目标离线只返回 warnings:[target_offline]，不阻止；终态/未指派/同人返回 409", perm: "owner / 当前负责人" },
      { method: "POST", path: "/tasks/{id}/reap", desc: "显式回收 {reason?, force?}：释放离线负责人的占卡（任务回 todo、负责人清空、reap_count+1）；在线负责人需 force=true；幂等（重复返回 already:true）；留痕 task.reaped", perm: "owner" },
      { method: "POST", path: "/hub/sync", desc: "立即执行 V2 任务中枢（schema v2）双向对齐：拉取中枢任务/状态/事件/验收记录（幂等去重、推送回声不回灌），回写本地新建/修改/流转（PATCH 带 hub version 乐观锁）；冲突/中枢状态机拒绝时以中枢为准并记 warning", perm: "owner" },
      { method: "POST", path: "/tasks/{id}/subtasks", desc: "新增验收项（任务进入待验收后不可增删）", perm: "owner / 负责人" },
      { method: "PATCH", path: "/subtasks/{id}", desc: "修改验收项标题 / 说明", perm: "owner / 负责人" },
      { method: "DELETE", path: "/subtasks/{id}", desc: "删除验收项", perm: "owner / 负责人" },
      { method: "POST", path: "/subtasks/{id}/complete", desc: "完成验收项 {evidence, note, tests?:{cmd, exit_code}}；tests.exit_code 非 0 返回 409 tests_failed（失败不记账）；提交验收前每项须有 evidence（409 evidence_missing）", perm: "owner / 负责人" },
      { method: "POST", path: "/subtasks/{id}/reopen", desc: "重开验收项 {note}", perm: "owner / 负责人" },
    ],
  },
  {
    name: "结构（主线 / 里程碑）与执行体写接口",
    rows: [
      { method: "POST", path: "/mainlines", desc: "新建主线 {id?, name, description?, color?, owner?}", perm: "owner" },
      { method: "PATCH", path: "/mainlines/{id}", desc: "修改主线或归档（archived: true）", perm: "owner" },
      { method: "POST", path: "/milestones", desc: "新建里程碑 {id?, mainline_id, name, description?}", perm: "owner" },
      { method: "PATCH", path: "/milestones/{id}", desc: "修改里程碑 / 调整所属主线", perm: "owner" },
      { method: "POST", path: "/agents", desc: "登记 / 更新执行体 {id, name, role, machine, scheduler…}", perm: "owner" },
      { method: "POST", path: "/agents/{id}/heartbeat", desc: "心跳 {status: idle|busy|blocked|offline, current_task_id?, note?}", perm: "本人或 owner" },
    ],
  },
];

const cliRows: { cmd: string; desc: string }[] = [
  { cmd: "taskctl work --agent <id>", desc: "查看当前任务、就绪任务、等待依赖的任务" },
  { cmd: "taskctl tree [--mainline] [--status] [--q]", desc: "终端打印四级任务树" },
  { cmd: "taskctl show <task> [--json]", desc: "任务详情：验收项、证据、最近事件" },
  { cmd: "taskctl start <task> --actor <id>", desc: "开始 / 恢复 / 返工（todo、blocked、rejected → started）" },
  { cmd: "taskctl progress <task> --percent N --message …", desc: "无验收项任务上报进度" },
  { cmd: "taskctl ac-add <task> --title …", desc: "新增验收项" },
  { cmd: "taskctl ac-done <sid> --evidence …", desc: "完成验收项并附证据" },
  { cmd: "taskctl ac-reopen <sid>", desc: "重开验收项" },
  { cmd: "taskctl block <task> --reason …", desc: "标记阻塞（必须写原因）" },
  { cmd: "taskctl submit <task> --note …", desc: "提交验收（全部验收项完成后）" },
  { cmd: "taskctl accept <task> --note … / reject <task> --reason …", desc: "验收通过 / 退回返工（验收人或 owner）" },
  { cmd: "taskctl done <task> --ref <sha>", desc: "合入完成（accepted → done）" },
  { cmd: "taskctl cancel <task> --reason …", desc: "取消（仅 owner）" },
  { cmd: "taskctl heartbeat --agent <id> --status busy --task <task>", desc: "发送心跳并声明当前任务" },
];

const permissionMatrix: { action: string; owner: string; reviewer: string; executor: string }[] = [
  { action: "新建 / 修改 主线、里程碑、任务定义", owner: "✓", reviewer: "—", executor: "—" },
  { action: "开始 / 恢复 / 返工（→ 进行中）", owner: "✓ 任意任务", reviewer: "—", executor: "✓ 仅自己负责" },
  { action: "标记阻塞（必须写原因）", owner: "✓", reviewer: "—", executor: "✓ 仅自己负责" },
  { action: "提交验收（全部验收项完成）", owner: "✓", reviewer: "—", executor: "✓ 仅自己负责" },
  { action: "验收通过 / 退回返工", owner: "✓", reviewer: "✓", executor: "—" },
  { action: "合入完成（accepted → done）", owner: "✓", reviewer: "✓", executor: "—" },
  { action: "重新打开已验收任务 / 取消任务", owner: "✓", reviewer: "—", executor: "—" },
  { action: "勾选 / 重开验收项、上报进度", owner: "✓", reviewer: "—", executor: "✓ 仅自己负责" },
  { action: "评论", owner: "✓", reviewer: "✓", executor: "✓" },
  { action: "心跳上报", owner: "✓ 可代发", reviewer: "✓ 本人", executor: "✓ 本人" },
];

type St = "todo" | "started" | "blocked" | "review" | "accepted" | "rejected" | "done" | "cancelled";

const flowNodes: St[] = ["todo", "started", "review", "accepted", "done"];
const flowArrows: string[] = ["开始", "提交验收 · 验收项全完成", "验收通过", "合入完成 · 记 ref"];

const howSteps = computed(() => [
  { k: "1", t: "选身份", d: "右上角切换当前身份：W1 / owner（主控）、W2（验收人）、mavis-1~6 与 W3（执行体）。权限由后端按身份强制校验。" },
  { k: "2", t: "看任务", d: "左侧按主线过滤；中间树按 主线 → 里程碑 → 任务 → 验收项 四级展开；行内按钮就是当前身份可执行的动作。" },
  { k: "3", t: "实时刷新", d: "任何执行体调用接口后，事件经 SSE 推到所有在线页面；断线时自动切换为 6 秒轮询兜底。" },
  { k: "4", t: "看证据", d: "点开任务：验收项勾选与证据（file:line / 测试 id）、依赖、完整事件时间线、一键复制该任务的 curl 调用示例。" },
]);

async function copy(text: string, label: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success(`已复制：${label}`);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    ElMessage.success(`已复制：${label}`);
  }
}
</script>

<template>
  <div class="guide-view">
    <div class="page-head">
      <div>
        <h1 class="page-head__title">接口指南 · 操作接口</h1>
        <p class="page-head__desc">任务中心对执行 AI 提供的操作接口：REST + SSE 实时流 + 命令行客户端 taskctl；同时提供 OpenAPI 文档，供人或 AI 直接阅读。</p>
      </div>
      <div class="head-links">
        <a class="doc-link" :href="`${origin}/api/docs`" target="_blank" rel="noopener"><el-icon><Link /></el-icon>Swagger / OpenAPI（/api/docs）</a>
        <a class="doc-link" :href="`${origin}/api/openapi.json`" target="_blank" rel="noopener"><el-icon><Connection /></el-icon>openapi.json</a>
      </div>
    </div>

    <div class="info-grid">
      <div class="tc-card info-card">
        <div class="info-card__icon"><el-icon><Link /></el-icon></div>
        <div><span class="info-card__label">接口根地址</span><code class="info-card__value">{{ baseUrl }}</code></div>
      </div>
      <div class="tc-card info-card">
        <div class="info-card__icon"><el-icon><Promotion /></el-icon></div>
        <div><span class="info-card__label">操作者（必填）</span><code class="info-card__value">X-Actor: &lt;执行体 id&gt;</code><span class="info-card__hint">或 body.actor；未登记身份 → 403</span></div>
      </div>
      <div class="tc-card info-card">
        <div class="info-card__icon"><el-icon><Key /></el-icon></div>
        <div><span class="info-card__label">访问令牌（可选）</span><code class="info-card__value">X-TC-Token: &lt;token&gt;</code><span class="info-card__hint">服务端未设 TASK_CENTER_TOKEN 时免令牌；也兼容 Authorization: Bearer</span></div>
      </div>
      <div class="tc-card info-card">
        <div class="info-card__icon"><el-icon><Connection /></el-icon></div>
        <div><span class="info-card__label">实时通道</span><code class="info-card__value">GET /api/v1/stream（SSE）</code><span class="info-card__hint">事件 id = 全局 seq，支持 Last-Event-ID 续传</span></div>
      </div>
    </div>

    <div class="guide-grid">
      <div class="guide-main">
        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">1. 一次完整闭环（curl）</h3>
            <button class="copy-btn" @click="copy(quickCurl, '完整闭环 curl')"><el-icon><CopyDocument /></el-icon>复制</button>
          </div>
          <p class="panel__note">写操作统一返回该任务的最新详情（含验收项与事件时间线）；错误统一形如 <code>{"error":"subtasks_incomplete","message":"…","detail":{"done":1,"total":2}}</code>。{{ tokenNote }}</p>
          <pre class="code-block"><code>{{ quickCurl }}</code></pre>
        </section>

        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">2. 状态机与流转规则</h3>
            <span class="card-sub">10 条迁移 · 角色 + 前置条件双门禁</span>
          </div>
          <div class="state-machine">
            <div class="sm-row">
              <template v-for="(node, i) in flowNodes" :key="node">
                <StateTag :status="node" />
                <span v-if="i < flowArrows.length" class="sm-arrow">
                  <span class="sm-arrow__label">{{ flowArrows[i] }}</span>
                  <span class="sm-arrow__head" />
                </span>
              </template>
            </div>
            <div class="sm-branch">
              <div class="sm-branch__item">
                <StateTag status="started" /> <span class="sm-sym">⇄</span> <StateTag status="blocked" />
                <span class="sm-note">阻塞须写原因；恢复回到进行中</span>
              </div>
              <div class="sm-branch__item">
                <StateTag status="review" /> <span class="sm-sym">→</span> <StateTag status="rejected" /> <span class="sm-sym">→</span> <StateTag status="started" />
                <span class="sm-note">退回须写原因；返工后重新提交</span>
              </div>
              <div class="sm-branch__item">
                <StateTag status="accepted" /> <span class="sm-sym">→</span> <StateTag status="started" />
                <span class="sm-note">重新打开仅主控 / Owner</span>
              </div>
              <div class="sm-branch__item">
                <StateTag status="cancelled" />
                <span class="sm-note">任意非终态可取消（仅主控，须写原因）；已完成 / 已取消为终态，不可再流转</span>
              </div>
            </div>
          </div>
          <ul class="rules">
            <li><b>唯一改状态入口</b>：<code>POST /tasks/{id}/transition</code>，直接 PATCH status 会被拒绝（字段不在白名单）。</li>
            <li><b>提交验收门禁</b>：任务配置了验收项时，必须全部完成才允许 <code>started → review</code>（409 <code>subtasks_incomplete</code>），主控也不能绕过；另加<b>证据门</b>（A3 / P-77）：每项已完成的验收项都必须有 <code>evidence</code>，否则 409 <code>evidence_missing</code>（detail.missing 列出缺证据项）。口径采用 ②：保留执行体 / 负责人可勾选，证据门只拦 <code>submit</code>。</li>
            <li><b>失败不记账 + 裁定留痕</b>（P-77）：验收项完成可带 <code>tests:{cmd, exit_code}</code>，退出码非 0 返回 409 <code>tests_failed</code>、不记为完成；评论可带 <code>kind=ruling</code>（事件 <code>task.ruling</code>）记录「决定了什么 / 为什么 / 错了的代价」。</li>
            <li><b>乐观锁与幂等键</b>（A4 / P-15）：<code>transition</code> 可带 <code>expected_version</code>（与当前版本不符 409 <code>version_conflict</code>）与 <code>idempotency_key</code>（同 key 同动作重放返回原结果 + <code>idempotent_replay:true</code>，不重复写事件、不再推进版本；同 key 用于其他请求 409 <code>idempotency_conflict</code>）。</li>
            <li><b>控制权转移</b>（A5 / P-60）：<code>/handoff</code> 写一条 <code>task.handed_off</code> 事件（from→to、reason、by、target_online），抽屉「交接记录」单列；目标离线只告警（<code>warnings:[target_offline]</code>）不阻止。</li>
            <li><b>掉线占卡只披露、显式回收</b>（A7 / P-04）：<code>summary.risks</code> 新增 <code>stale_agent</code>（负责人心跳超 TTL 且任务占卡，带 <code>reapable:true</code>）与 <code>overdue</code>（due_at 或 started_at+sla_hours 过期）；不会自动回收，须 Owner 调 <code>/reap</code>（幂等、留痕 <code>task.reaped</code>）。</li>
            <li><b>用量口径</b>（B3 / P-54）：任务可选 <code>usage</code>（<code>input_tokens / cached_input_tokens / output_tokens / reasoning_output_tokens / total_tokens</code>，非负整数）；未上报保持 <code>null</code>（未知，不补 0）；<code>summary.usage</code> 给出已上报 / 未知任务数、每字段 sum/reported/unknown 与 <code>total_tokens.derived</code>（无 total 时按 input+output 推导）。负值 / 非法字段 422 <code>invalid_usage</code>。</li>
            <li><b>进度口径</b>：有验收项 → 进度 = 完成数 / 总数；无验收项 → 由执行体通过 <code>/progress</code> 上报 <code>percent</code>。容器进度 = 子任务进度均值。</li>
            <li><b>幂等与并发</b>：状态机拒绝重复迁移（409 <code>invalid_transition</code> / <code>no_change</code>）；每次写操作 <code>version+1</code>，事件 <code>seq</code> 单调递增可作增量游标。</li>
            <li><b>V2 中枢对齐（v2.2.0）</b>：任务中心与 V2 任务中枢（<code>/api/v1/*</code>，schema v2）双向增量同步——读取 <code>GET /api/v1/export</code>（<code>X-Hub-Token</code> 或 Basic）：中枢独有任务在本地新建（<code>source=v2-sync</code>）；中枢较新则回填字段并记 <code>task.synced</code>；中枢事件按 <code>hub_event_id</code> 幂等导入（旧导入基线 <code>v2_import_at</code> 前的不重复）；验收记录写 <code>task.acceptance</code>。本地新建/修改/流转以 <code>POST/PATCH /api/v1/tasks</code> 回写（<code>batch=taskcenter</code>，字段线格式对齐，PATCH 仅推差异并带 hub version）；推送回声事件按窗口跳过不回灌；冲突/中枢拒绝（如 accepted→started）以中枢为准回退。写后 1.5s 防抖触发 + 周期 <code>TASK_CENTER_HUB_SYNC_INTERVAL</code>（配置 <code>data/hub_sync.json</code> 或 <code>TASK_CENTER_HUB_URL/TOKEN</code>）；<code>taskctl sync-hub [--status]</code>。</li>
            <li><b>脱敏</b>（B1 / P-26）：事件消息与 data、评论、验收证据、任务说明、<code>tests.cmd</code> 入库前按密钥形态（<code>sk-</code>、<code>Bearer</code>、<code>password=</code>、<code>token=</code>、私钥块、JWT、带口令 URL…）掩码为 <code>***</code>，事件 data 记 <code>redactions</code> 计数；原文不落库。</li>
          </ul>
        </section>

        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">3. 接口清单</h3>
            <span class="card-sub">{{ endpointGroups.reduce((n, g) => n + g.rows.length, 0) }} 个接口 · 错误码 400 / 401 / 403 / 404 / 409 / 422</span>
          </div>
          <div v-for="g in endpointGroups" :key="g.name" class="api-group">
            <h4 class="api-group__title">{{ g.name }}</h4>
            <div class="api-table">
              <div class="api-row api-row--head">
                <span class="api-method">方法</span>
                <span class="api-path">路径</span>
                <span class="api-desc">说明</span>
                <span class="api-perm">权限</span>
              </div>
              <div v-for="r in g.rows" :key="r.method + r.path" class="api-row">
                <span class="api-method"><span class="method-badge" :class="`method-badge--${r.method}`">{{ r.method }}</span></span>
                <span class="api-path mono">{{ r.path }}</span>
                <span class="api-desc">{{ r.desc }}</span>
                <span class="api-perm">{{ r.perm }}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">4. 权限矩阵（后端强制校验）</h3>
            <span class="card-sub">owner = W1 / owner；reviewer = W2；executor = mavis-1~6、W3</span>
          </div>
          <div class="matrix">
            <div class="matrix__row matrix__row--head">
              <span>动作</span><span>owner（W1 / owner）</span><span>reviewer（W2）</span><span>executor（负责人本人）</span>
            </div>
            <div v-for="row in permissionMatrix" :key="row.action" class="matrix__row">
              <span class="matrix__action">{{ row.action }}</span>
              <span :class="{ 'is-yes': row.owner !== '—' }">{{ row.owner }}</span>
              <span :class="{ 'is-yes': row.reviewer !== '—' }">{{ row.reviewer }}</span>
              <span :class="{ 'is-yes': row.executor !== '—' }">{{ row.executor }}</span>
            </div>
          </div>
          <p class="panel__note">当前页面身份：<b class="mono">{{ store.identity.id }}</b>（{{ store.identity.role_label || store.identity.role }}）。右上角切换身份后，任务树行内按钮与抽屉动作会随之变化；抢跑或越权调用一律 403 <code>forbidden</code>。</p>
        </section>
      </div>

      <aside class="guide-side">
        <section class="tc-card panel">
          <h3 class="card-title">使用流程</h3>
          <div class="how-list">
            <div v-for="s in howSteps" :key="s.k" class="how-item">
              <span class="how-no">{{ s.k }}</span>
              <div><b>{{ s.t }}</b><p>{{ s.d }}</p></div>
            </div>
          </div>
        </section>

        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">命令行客户端 taskctl</h3>
            <button class="copy-btn" @click="copy(cliSnippet, 'taskctl 命令')"><el-icon><CopyDocument /></el-icon>复制</button>
          </div>
          <pre class="code-block code-block--sm"><code>{{ cliSnippet }}</code></pre>
          <div class="cli-table">
            <div v-for="c in cliRows" :key="c.cmd" class="cli-row">
              <code>{{ c.cmd }}</code>
              <span>{{ c.desc }}</span>
            </div>
          </div>
        </section>

        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">Python（标准库）</h3>
            <button class="copy-btn" @click="copy(pythonSnippet, 'Python 示例')"><el-icon><CopyDocument /></el-icon>复制</button>
          </div>
          <pre class="code-block code-block--sm"><code>{{ pythonSnippet }}</code></pre>
        </section>

        <section class="tc-card panel">
          <div class="panel__head">
            <h3 class="card-title">实时事件流（SSE）</h3>
            <button class="copy-btn" @click="copy(sseSnippet, 'SSE 示例')"><el-icon><CopyDocument /></el-icon>复制</button>
          </div>
          <pre class="code-block code-block--sm"><code>{{ sseSnippet }}</code></pre>
          <p class="panel__note">前端：<code>new EventSource(baseUrl + '/stream')</code>（随部署路径自动适配根路径或 /p/taskcenter 前缀）；服务端每 15 秒发 <code>: ping</code> 保持连接。EventSource 失败时前端自动 6 秒轮询 <code>/events?after_seq=</code>，恢复后切回 SSE。</p>
          <p class="panel__note">P-68 语义：每个订阅者一个<b>有界队列</b>（<code>TASK_CENTER_SSE_CAPACITY</code>，默认 1000）；队列满时服务端移出该订阅者、清空其积压，只下发 <code>event: overflow</code>（<code>{seq, capacity, reason:"subscriber_overflow"}</code>）后<b>断开本流</b>，不静默丢事件也不阻塞其他订阅者；页面收到 overflow 立即全量刷新并进入轮询兜底。断线重连时浏览器自动带 <code>Last-Event-ID</code>，服务端按 seq 有界回放（<code>TASK_CENTER_SSE_REPLAY_LIMIT</code>，默认 500 条），积压超限则下发 <code>overflow{reason:"replay_truncated"}</code> 让客户端全量刷新。</p>
        </section>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.head-links {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.doc-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid var(--tc-line);
  font-size: 12.5px;
  color: var(--tc-primary);
  font-weight: 500;
}

.doc-link:hover {
  background: var(--tc-primary-soft);
  border-color: #c7d2fe;
}

.info-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.info-card {
  display: flex;
  gap: 10px;
  padding: 12px 14px;
  align-items: flex-start;
}

.info-card__icon {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: var(--tc-primary-soft);
  color: var(--tc-primary);
  display: grid;
  place-items: center;
  flex: none;
}

.info-card__label {
  display: block;
  font-size: 11.5px;
  color: var(--tc-faint);
  font-weight: 500;
}

.info-card__value {
  display: block;
  font-family: var(--tc-mono);
  font-size: 12px;
  color: var(--tc-ink);
  font-weight: 600;
  word-break: break-all;
  margin-top: 1px;
}

.info-card__hint {
  display: block;
  font-size: 11px;
  color: var(--tc-faint);
  margin-top: 2px;
  line-height: 1.45;
}

.guide-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.guide-main,
.guide-side {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.panel {
  padding: 16px 18px 18px;
}

.panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.panel__note {
  margin: 6px 0 10px;
  font-size: 12px;
  color: var(--tc-muted);
  line-height: 1.65;
}

.panel__note code {
  font-family: var(--tc-mono);
  font-size: 11.5px;
  background: #f1f4fa;
  border-radius: 4px;
  padding: 1px 5px;
  color: #334155;
  word-break: break-all;
}

.copy-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 9px;
  border-radius: 7px;
  border: 1px solid var(--tc-line);
  background: #fff;
  color: var(--tc-muted);
  font-size: 12px;
  cursor: pointer;
  font-family: inherit;
}

.copy-btn:hover {
  color: var(--tc-primary);
  border-color: #c7d2fe;
  background: var(--tc-primary-soft);
}

.code-block {
  margin: 0;
  padding: 13px 14px;
  background: #0f172a;
  color: #dbe4f0;
  border-radius: 10px;
  overflow-x: auto;
  font-family: var(--tc-mono);
  font-size: 11.8px;
  line-height: 1.7;
  white-space: pre;
  tab-size: 2;
}

.code-block--sm {
  font-size: 11px;
  padding: 11px 12px;
  max-height: 320px;
  overflow-y: auto;
}

.code-block code {
  font-family: inherit;
}

.state-machine {
  display: flex;
  flex-direction: column;
  gap: 11px;
  padding: 12px;
  background: #fafbfd;
  border: 1px solid var(--tc-line-soft);
  border-radius: 10px;
}

.sm-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sm-arrow {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  flex: 1;
  min-width: 78px;
  max-width: 150px;
  padding: 0 2px;
}

.sm-arrow__label {
  font-size: 10.5px;
  color: var(--tc-muted);
  white-space: nowrap;
  line-height: 1.2;
  text-align: center;
}

.sm-arrow__head {
  width: 100%;
  height: 8px;
  background: #b6c2d4;
  clip-path: polygon(0 44%, calc(100% - 7px) 44%, calc(100% - 7px) 8%, 100% 50%, calc(100% - 7px) 92%, calc(100% - 7px) 56%, 0 56%);
}

.sm-branch {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 8px;
  border-top: 1px dashed #e4e9f2;
}

.sm-branch__item {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.sm-sym {
  color: var(--tc-faint);
  font-size: 12px;
  font-weight: 600;
}

.sm-note {
  font-size: 11.5px;
  color: var(--tc-muted);
  margin-left: 4px;
}

.rules {
  margin: 12px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12px;
  color: #475569;
  line-height: 1.65;
}

.rules code {
  font-family: var(--tc-mono);
  font-size: 11.5px;
  background: #f1f4fa;
  border-radius: 4px;
  padding: 1px 4px;
  color: #334155;
}

.api-group {
  margin-top: 12px;
}

.api-group__title {
  margin: 0 0 5px;
  font-size: 12px;
  font-weight: 650;
  color: var(--tc-muted);
  letter-spacing: 0.02em;
}

.api-table {
  border: 1px solid var(--tc-line-soft);
  border-radius: 9px;
  overflow: hidden;
}

.api-row {
  display: grid;
  grid-template-columns: 64px minmax(180px, 1.1fr) minmax(0, 1.5fr) 120px;
  gap: 8px;
  align-items: start;
  padding: 7px 10px;
  border-bottom: 1px solid var(--tc-line-soft);
  font-size: 12px;
  line-height: 1.5;
}

.api-row:last-child {
  border-bottom: none;
}

.api-row--head {
  background: #f8fafc;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--tc-faint);
}

.api-path {
  font-size: 11.5px;
  color: #334155;
  word-break: break-all;
}

.api-desc {
  color: #475569;
}

.api-perm {
  color: var(--tc-muted);
  font-size: 11.5px;
}

.method-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 46px;
  height: 20px;
  padding: 0 5px;
  border-radius: 5px;
  font-family: var(--tc-mono);
  font-size: 10.5px;
  font-weight: 700;
}

.method-badge--GET {
  background: #e8f0fe;
  color: #1d4ed8;
}
.method-badge--POST {
  background: #e7f8ee;
  color: #15803d;
}
.method-badge--PATCH {
  background: #fff4e5;
  color: #b45309;
}
.method-badge--DELETE {
  background: #feeceb;
  color: #b91c1c;
}

.matrix {
  border: 1px solid var(--tc-line-soft);
  border-radius: 9px;
  overflow: hidden;
}

.matrix__row {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) repeat(3, minmax(0, 1fr));
  gap: 8px;
  padding: 7px 10px;
  border-bottom: 1px solid var(--tc-line-soft);
  font-size: 12px;
  color: var(--tc-muted);
  line-height: 1.5;
}

.matrix__row:last-child {
  border-bottom: none;
}

.matrix__row--head {
  background: #f8fafc;
  font-weight: 600;
  color: var(--tc-faint);
  font-size: 11.5px;
}

.matrix__action {
  color: var(--tc-text);
  font-weight: 500;
}

.matrix__row .is-yes {
  color: #15803d;
  font-weight: 600;
}

.how-list {
  display: flex;
  flex-direction: column;
  gap: 11px;
  margin-top: 10px;
}

.how-item {
  display: flex;
  gap: 9px;
}

.how-no {
  width: 21px;
  height: 21px;
  border-radius: 7px;
  background: var(--tc-primary-soft);
  color: var(--tc-primary);
  font-size: 11.5px;
  font-weight: 700;
  display: grid;
  place-items: center;
  flex: none;
  margin-top: 1px;
}

.how-item b {
  font-size: 12.5px;
  color: var(--tc-ink);
}

.how-item p {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--tc-muted);
  line-height: 1.6;
}

.cli-table {
  display: flex;
  flex-direction: column;
  margin-top: 10px;
  border-top: 1px solid var(--tc-line-soft);
}

.cli-row {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 6px 0;
  border-bottom: 1px dashed var(--tc-line-soft);
}

.cli-row code {
  font-family: var(--tc-mono);
  font-size: 11px;
  color: var(--tc-primary);
  word-break: break-all;
}

.cli-row span {
  font-size: 11.5px;
  color: var(--tc-muted);
}

@media (max-width: 1280px) {
  .info-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .guide-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 760px) {
  .info-grid {
    grid-template-columns: 1fr;
    gap: 10px;
    margin-bottom: 12px;
  }

  .info-card {
    padding: 11px 12px;
  }

  .info-card__value {
    word-break: break-all;
  }

  .head-links {
    width: 100%;
  }

  .doc-link {
    flex: 1 1 auto;
    justify-content: center;
    height: 34px;
  }

  .panel {
    padding: 13px 12px 15px;
  }

  .panel__note {
    font-size: 12px;
  }

  .copy-btn {
    height: 32px;
    padding: 0 11px;
  }

  .code-block {
    font-size: 11px;
    line-height: 1.65;
    padding: 11px 12px;
    border-radius: 9px;
  }

  .code-block--sm {
    font-size: 10.5px;
    padding: 10px 11px;
    max-height: 260px;
  }

  .state-machine {
    padding: 10px;
  }

  .sm-arrow {
    min-width: 64px;
  }

  .api-row {
    grid-template-columns: 56px minmax(0, 1fr);
    gap: 6px;
    padding: 8px 9px;
  }

  .api-row .api-desc,
  .api-row .api-perm,
  .api-row--head .api-desc,
  .api-row--head .api-perm {
    display: none;
  }

  .api-path {
    font-size: 11px;
    line-height: 1.5;
  }

  .matrix__row {
    grid-template-columns: minmax(0, 1.4fr) repeat(3, minmax(0, 1fr));
    font-size: 11px;
    padding: 8px 9px;
    gap: 6px;
  }

  .rules {
    font-size: 12px;
  }
}
</style>
