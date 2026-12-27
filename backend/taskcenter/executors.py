"""执行体规则管理：3 台机器 + 9 个槽位的设定、提示词生成与托管写入。

数据表：executor_machines / executor_slots（首次启动按默认种子补齐，不覆盖已编辑内容）；
全局红线存 meta 表 ``executor_global_rules``。生成的提示词写入：
  * 数据库 executor_slots.managed_prompt（界面与审计读）
  * ``<runtime>/plan/executor-prompts/<slot>.md``（供调度器/人工引用）
  * ``<runtime>/plan/executor-rules.json``（机器可读快照）
写操作仅主控 / Owner（由路由层校验后传入 actor）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import domain as D
from . import service as S
from .config import Settings
from .db import Database

GLOBAL_KEY = "executor_global_rules"
DEFAULT_GLOBAL_RULES = "\n".join(
    [
        "口令 / token / 密钥绝不写入任何文件、日志或输出。",
        "不越出本槽位授权的写范围；共享文件只读，除非工作包明确授权。",
        "不代 owner 拍板；灰区只列明选项与影响，等 owner 决定。",
        "不造假证据：file:line、测试结果、耗时必须真实且可复跑。",
        "无变化只读退出，不刷日志、不改状态。",
        "唯一 git 提交人为 W1；其他槽位不做 git 写操作。",
    ]
)

MACHINE_COLS = [
    "id", "code", "name", "role", "os", "python_path", "repo_path", "shared_dir",
    "drive_map", "ssh_access", "public_net", "github_use", "scheduler_note", "notes",
    "sort_order", "updated_at", "updated_by",
]
MACHINE_EDITABLE = [
    "code", "name", "role", "os", "python_path", "repo_path", "shared_dir",
    "drive_map", "ssh_access", "public_net", "github_use", "scheduler_note", "notes",
]

SLOT_COLS = [
    "id", "agent_id", "name", "machine_id", "kind", "scheduler", "trigger_text", "title",
    "duties", "traits", "prompt_source", "prompt_file", "managed_prompt",
    "sort_order", "updated_at", "updated_by",
]
SLOT_EDITABLE = [
    "agent_id", "name", "machine_id", "kind", "scheduler", "trigger_text", "title",
    "duties", "traits", "prompt_source", "prompt_file",
]

KIND_META = {
    "workbuddy": {"label": "WorkBuddy 自动任务"},
    "marvis": {"label": "马维斯定时值守"},
    "inbox": {"label": "事件驱动（inbox）"},
}

DEFAULT_MACHINES: list[dict[str, Any]] = [
    {
        "id": "TTT", "sort_order": 1, "code": "TTT002", "name": "本机 TTT002",
        "role": "主控机 / 值守机（W1 + M1~M3）",
        "os": "Windows 10/11（主机名 TTT002，4 核 / 16GB 级工作机）",
        "python_path": "C:/Users/guo/AppData/Local/Programs/Python/Python312/python.exe",
        "repo_path": "L:/githubworkspace/云匠矩阵-V2.0",
        "shared_dir": "L:/githubworkspace（本机盘：云匠矩阵-V2.0 / rhgc-projects / 范例库）",
        "drive_map": "L: = 本机工程盘；与移动云电脑的 Z: 指向同一份共享目录",
        "ssh_access": "出站：ssh tccloud（~/.ssh/config 别名，密钥 ~/.ssh/id_ed25519_rhgc，BatchMode 免密）；须用 OpenSSH 10.3（PortableGit）置 PATH 首位，7.6p1/8.1p1 不识别 PubkeyAcceptedAlgorithms",
        "public_net": "可出网；watch 进程经 ssh -R 隧道把本机 6 个管理端口挂到公网网关（49.233.165.182:8000）",
        "github_use": "已装 Git；~/.ssh/id_ed25519_github → 账号 guojingsong；已纳管 task-center / agent-desk；唯一提交人 W1",
        "scheduler_note": "WorkBuddy 自动化 ×4（W1，:06/:20/:40/:58）+ 马维斯 M1~M3 各 A/B 两条",
        "notes": "watch 看护、W1 值守巡检、M1~M3 常驻；开机启动项 v2-hub-tunnel.cmd；启动 watch 需正确 PATH。",
    },
    {
        "id": "MOBILE", "sort_order": 2, "code": "CLOUD-PC", "name": "移动云电脑（马维斯 4~6 / W2）",
        "role": "独立验收与核验机（W2 + M4~M6）",
        "os": "Windows（移动云电脑，待机上人员补主机名）",
        "python_path": "C:/Program Files/Python312/python.exe（不存在时用 py -3.12 或 python）",
        "repo_path": "Z:/githubworkspace/云匠矩阵-V2.0",
        "shared_dir": "Z:/githubworkspace（共享盘，等同本机 L:/githubworkspace）",
        "drive_map": "Z: ↔ 本机 TTT 的 L:（同一份共享盘；路径前缀不同的同一目录）",
        "ssh_access": "不设入站 SSH；仅通过共享盘 Z: 读写；需从本机 ssh 时走 tccloud 而非本机",
        "public_net": "受限：只通过共享盘协作，不直接访问公网任务中枢",
        "github_use": "未配置 GitHub 凭据；不执行 git 提交，工作区只读",
        "scheduler_note": "WorkBuddy W2 4 档（:11/:26/:41/:56，待建）+ 马维斯 M4~M6 各 A/B（待建）",
        "notes": "W2 只写 _runtime/deliveries/W2/；M4~M6 只读参考仓并写各自交付目录；定时任务需 owner 在云电脑上创建。",
    },
    {
        "id": "CLOUD", "sort_order": 3, "code": "tccloud", "name": "腾讯云主机 tccloud（W3）",
        "role": "公网网关与 W3 待命复核机",
        "os": "Windows Server 2022（hostname 10_2_0_8，4GB 内存，C: 磁盘紧张）",
        "python_path": "C:/Users/administrator/AppData/Local/Programs/Python/Python312/python.exe（PATH 里的 3.8.6 不要用）",
        "repo_path": "C:/rhgc/w3",
        "shared_dir": "无共享盘（看不到 L:/Z:）；交换目录 C:/rhgc/w3/inbox 与 C:/rhgc/w3/outbox；另有 C:/rhgc/hub 网关、C:/rhgc/task-center",
        "drive_map": "无盘符映射（独立主机）",
        "ssh_access": "入站：ssh tccloud（49.233.165.182:22，administrator，密钥 ~/.ssh/id_ed25519_rhgc，BatchMode）；内部 8443 仅机内可达",
        "public_net": "公网 IP 49.233.165.182；网关 8000/8443；任务中枢、看板、任务中心部署于此",
        "github_use": "C:/Users/administrator/.ssh/id_ed25519_github（账号 guojingsong）；task-center 公网仓部署在 C:/rhgc/task-center",
        "scheduler_note": "无定时任务（事件驱动）：W1 经 v2_hub.py w3 push 投任务书到 C:/rhgc/w3/inbox/",
        "notes": "W3 独立复核；结果写 outbox 由 W1 拉回；磁盘余量紧张，投递前先瘦身。",
    },
]

DEFAULT_SLOTS: list[dict[str, Any]] = [
    {
        "id": "W1", "sort_order": 1, "agent_id": "W1", "name": "W1 值守巡检（WorkBuddy 1 号）",
        "machine_id": "TTT", "kind": "workbuddy", "scheduler": "WorkBuddy 自动化 ×4",
        "trigger_text": ":06 / :20 / :40 / :58（hourly 错峰，约 15 分钟一轮）",
        "title": "主控 / 值守巡检 / 唯一提交人",
        "duties": "派工编排、验收与裁定记录、任务中枢与看板同步、执行体与调度看护、执行体规则维护、唯一 git 提交人；每日产出 QUEUE 巡检行与 owner 决策摘要。",
        "traits": "权限最高（fullAccess），可读写全仓与 _runtime；必须按 _runtime/plan/W1-值守巡检.md 与 人工处置规则-E1-E5.md 执行；不代写槽位交付物、不代 owner 拍板。",
        "prompt_source": "_runtime/plan/W1-值守巡检.md",
        "prompt_file": "_runtime/plan/executor-prompts/W1.md",
    },
    {
        "id": "W2", "sort_order": 2, "agent_id": "W2", "name": "W2 独立复核巡检（WorkBuddy 2 号）",
        "machine_id": "MOBILE", "kind": "workbuddy", "scheduler": "WorkBuddy 自动化 ×4（待建）",
        "trigger_text": ":11 / :26 / :41 / :56（待建；与 W1 错开 4~5 分钟）",
        "title": "独立验收方 / 回归测试站",
        "duties": "对 W1 派发的复核包在冻结树上独立复跑，出具通过/有条件通过/退回三档结论；只交付到 _runtime/deliveries/W2/，不回写产品代码。",
        "traits": "只读仓库；只写 deliveries/W2/；不信自述，只看复跑证据；不改任务库、不改看板、不追加 QUEUE；结果留档由 W1 入账。",
        "prompt_source": "_runtime/plan/W2-复核巡检.md",
        "prompt_file": "_runtime/plan/executor-prompts/W2.md",
    },
    {
        "id": "W3", "sort_order": 3, "agent_id": "W3", "name": "W3 腾讯云待命（WorkBuddy 3 号）",
        "machine_id": "CLOUD", "kind": "inbox", "scheduler": "无定时（事件驱动）",
        "trigger_text": "W1 投递任务书到 C:/rhgc/w3/inbox/ 触发；回执写 C:/rhgc/w3/outbox/",
        "title": "独立复核站（无共享盘）",
        "duties": "按 inbox 中的任务书做独立复核并写回执；维护腾讯云侧网关/任务中枢/任务中心等部署（在 owner 要求范围内）。",
        "traits": "看不到 L:/Z: 共享盘；不能访问本机仓库；材料随任务书投递；C: 磁盘紧张，先瘦身再投递；不修改本机仓库。",
        "prompt_source": "",
        "prompt_file": "_runtime/plan/executor-prompts/W3.md",
    },
    {
        "id": "M1", "sort_order": 4, "agent_id": "mavis-1", "name": "马维斯 1 号 · 网关线",
        "machine_id": "TTT", "kind": "marvis", "scheduler": "马维斯 A/B 两条",
        "trigger_text": ":00 / :30（每 30 分钟一轮）",
        "title": "执行体 · M1 网关与接入线",
        "duties": "承担 M1 线工作包（RS/unified_platform/gateway 及测试）与 INTEL 共享池取件：status → next → start → progress → check → done。",
        "traits": "一次只做一个包；只改工作包授权写范围；卡住写 BLOCKED.md；不自行提交 git。",
        "prompt_source": "_runtime/skills/v2-worker/references/schedule-prompt.md（块①）",
        "prompt_file": "_runtime/plan/executor-prompts/M1.md",
    },
    {
        "id": "M2", "sort_order": 5, "agent_id": "mavis-2", "name": "马维斯 2 号 · 观测线",
        "machine_id": "TTT", "kind": "marvis", "scheduler": "马维斯 A/B 两条",
        "trigger_text": ":10 / :40（每 30 分钟一轮）",
        "title": "执行体 · M2 评测与可观测线",
        "duties": "承担 M2 线工作包（observability 及测试）与 INTEL 共享池取件；协议同 M1。",
        "traits": "一次只做一个包；只改授权写范围；卡住写 BLOCKED.md；不自行提交 git。",
        "prompt_source": "_runtime/skills/v2-worker/references/schedule-prompt.md（块②）",
        "prompt_file": "_runtime/plan/executor-prompts/M2.md",
    },
    {
        "id": "M3", "sort_order": 6, "agent_id": "mavis-3", "name": "马维斯 3 号 · 契约线",
        "machine_id": "TTT", "kind": "marvis", "scheduler": "马维斯 A/B 两条",
        "trigger_text": ":20 / :50（每 30 分钟一轮）",
        "title": "执行体 · M3 契约线",
        "duties": "承担 M3 线工作包（contracts 及测试）与 INTEL 共享池取件；协议同 M1。",
        "traits": "一次只做一个包；只改授权写范围；卡住写 BLOCKED.md；不自行提交 git。",
        "prompt_source": "_runtime/skills/v2-worker/references/schedule-prompt.md（块③）",
        "prompt_file": "_runtime/plan/executor-prompts/M3.md",
    },
    {
        "id": "M4", "sort_order": 7, "agent_id": "mavis-4", "name": "马维斯 4 号 · 核验线（云电脑）",
        "machine_id": "MOBILE", "kind": "marvis", "scheduler": "马维斯 A/B 两条（待建）",
        "trigger_text": ":05 / :35（待建）",
        "title": "执行体 · M4 模式卡三态核验",
        "duties": "只读核验模式卡/参考项目并交付 verdicts.tsv、evidence.json、report.md；也参与 INTEL 共享池取件。",
        "traits": "月电脑上按 Z: 路径读写；只读参考仓，只写 deliveries/M4/；定时任务待 owner 创建。",
        "prompt_source": "_runtime/skills/v2-worker/references/schedule-prompt.md（块④）",
        "prompt_file": "_runtime/plan/executor-prompts/M4.md",
    },
    {
        "id": "M5", "sort_order": 8, "agent_id": "mavis-5", "name": "马维斯 5 号 · 核验线（云电脑）",
        "machine_id": "MOBILE", "kind": "marvis", "scheduler": "马维斯 A/B 两条（待建）",
        "trigger_text": ":15 / :45（待建）",
        "title": "执行体 · M5 模式卡三态核验",
        "duties": "只读核验模式卡并交付；也参与 INTEL 共享池取件。",
        "traits": "按 Z: 路径读写；只读参考仓，只写 deliveries/M5/；定时任务待 owner 创建。",
        "prompt_source": "_runtime/skills/v2-worker/references/schedule-prompt.md（块⑤）",
        "prompt_file": "_runtime/plan/executor-prompts/M5.md",
    },
    {
        "id": "M6", "sort_order": 9, "agent_id": "mavis-6", "name": "马维斯 6 号 · 深筛线（云电脑）",
        "machine_id": "MOBILE", "kind": "marvis", "scheduler": "马维斯 A/B 两条（待建）",
        "trigger_text": ":25 / :55（待建）",
        "title": "执行体 · M6 参考项目深筛",
        "duties": "只读深筛参考项目并交付 screening.tsv / drafts；也参与 INTEL 共享池取件。",
        "traits": "按 Z: 路径读写；只读参考仓，只写 deliveries/M6/；定时任务待 owner 创建。",
        "prompt_source": "_runtime/skills/v2-worker/references/schedule-prompt.md（块⑥）",
        "prompt_file": "_runtime/plan/executor-prompts/M6.md",
    },
]

ENTRY_HINT = {
    "W1": "读取并严格执行 `{repo}/_runtime/plan/W1-值守巡检.md` 中的巡检流程，输出简短。",
    "W2": "读取并严格执行 `{repo}/_runtime/plan/W2-复核巡检.md` 中的复核流程，输出简短。",
    "W3": "巡检 `C:/rhgc/w3/inbox/` 的新任务书；按任务书复核，回执写入 `C:/rhgc/w3/outbox/`。",
}


def _now() -> str:
    return S.now_iso()


def _norm(p: str) -> str:
    return p.replace("\\", "/").rstrip("/")


def _row(conn, table: str, item_id: str, cols: list[str]) -> dict[str, Any] | None:
    r = conn.execute(f"SELECT * FROM {table} WHERE id=?", (item_id,)).fetchone()
    if not r:
        return None
    return {c: r[c] for c in cols if c in r.keys()}


def ensure_seed(db: Database) -> None:
    """补齐默认机器/槽位与全局红线（幂等，不覆盖已存在记录）。"""
    now = _now()
    with db.write() as conn:
        for m in DEFAULT_MACHINES:
            exists = conn.execute("SELECT 1 FROM executor_machines WHERE id=?", (m["id"],)).fetchone()
            if exists:
                continue
            cols = ["id", *MACHINE_EDITABLE, "sort_order", "updated_at", "updated_by"]
            vals = [m.get(c) if c in m else (1 if c == "sort_order" else (now if c == "updated_at" else "system")) for c in cols]
            conn.execute(
                "INSERT INTO executor_machines(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
                vals,
            )
        for s in DEFAULT_SLOTS:
            exists = conn.execute("SELECT 1 FROM executor_slots WHERE id=?", (s["id"],)).fetchone()
            if exists:
                continue
            cols = ["id", *SLOT_EDITABLE, "managed_prompt", "sort_order", "updated_at", "updated_by"]
            vals = [s.get(c) if c in s else ("" if c == "managed_prompt" else (s.get("sort_order", 0) if c == "sort_order" else (now if c == "updated_at" else "system"))) for c in cols]
            conn.execute(
                "INSERT INTO executor_slots(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
                vals,
            )
        if not conn.execute("SELECT 1 FROM meta WHERE key=?", (GLOBAL_KEY,)).fetchone():
            conn.execute("INSERT INTO meta(key,value) VALUES(?,?)", (GLOBAL_KEY, DEFAULT_GLOBAL_RULES))


def _global(conn) -> dict[str, Any]:
    r = conn.execute("SELECT value FROM meta WHERE key=?", (GLOBAL_KEY,)).fetchone()
    if not r:
        return {"rules": DEFAULT_GLOBAL_RULES, "updated_at": "", "updated_by": ""}
    try:
        data = json.loads(r["value"])
        if isinstance(data, dict):
            return {"rules": data.get("rules", DEFAULT_GLOBAL_RULES),
                    "updated_at": data.get("updated_at", ""), "updated_by": data.get("updated_by", "")}
    except Exception:
        pass
    return {"rules": r["value"], "updated_at": "", "updated_by": ""}


def _runtime_paths(settings: Settings) -> dict[str, Any]:
    runtime = Path(settings.runtime_dir) if settings.runtime_dir else None
    available = bool(runtime and runtime.is_dir())
    prompt_dir = (runtime / "plan" / "executor-prompts") if runtime else None
    return {
        "dir": _norm(str(runtime)) if runtime else "",
        "available": available,
        "prompt_dir": _norm(str(prompt_dir)) if prompt_dir else "",
        "snapshot": _norm(str(runtime / "plan" / "executor-rules.json")) if runtime else "",
        "prompt_rel": lambda slot_id: "_runtime/plan/executor-prompts/%s.md" % slot_id,
    }


def _deliveries_note(slot: dict[str, Any]) -> str:
    if slot["kind"] == "inbox":
        return "远端 `C:/rhgc/w3/outbox/`（由 W1 `v2_hub.py w3 pull` 拉回 `_runtime/deliveries/W3/`）"
    return "`%s/_runtime/deliveries/%s/`" % ("{repo}", slot["id"])


def build_prompt(slot: dict[str, Any], machine: dict[str, Any], global_rules: str) -> str:
    """按设定合成提示词（不读文件，纯函数，便于测试与预览）。"""
    repo = _norm(machine.get("repo_path") or "")
    sid = slot["id"]
    agent = slot.get("agent_id") or sid
    lines: list[str] = []
    lines.append("# 执行体提示词 · %s（%s）" % (sid, slot.get("name") or sid))
    lines.append("")
    lines.append("你是 **%s**（%s），角色：%s。" % (sid, slot.get("name") or sid, slot.get("title") or "执行体"))
    lines.append("所在机器：**%s**（%s）。" % (machine.get("name") or slot.get("machine_id"), machine.get("os") or ""))
    lines.append("")
    lines.append("## 1. 路径与运行环境")
    lines.append("- 仓库根：`%s`" % repo)
    lines.append("- Python：`%s`" % _norm(machine.get("python_path") or ""))
    lines.append("- 共享目录：%s" % (machine.get("shared_dir") or "无"))
    lines.append("- 盘符映射：%s" % (machine.get("drive_map") or "无"))
    if slot["kind"] == "inbox":
        lines.append("- 任务书目录：`C:/rhgc/w3/inbox/`（W1 投递）")
        lines.append("- 交付回执：`C:/rhgc/w3/outbox/`（W1 拉回）")
    else:
        lines.append("- 任务书目录：`%s/_runtime/dispatch/`（固定包）与任务中枢 / INTEL 共享池" % repo)
        lines.append("- 交付目录：`%s/_runtime/deliveries/%s/`（六信号：STARTED / PROGRESS.log / report.md / evidence.json / DONE；卡住写 BLOCKED.md）" % (repo, sid))
        lines.append("- 临时产物：`%s/_runtime/_%s_*/`，结项前清理" % (repo, sid.lower()))
    lines.append("- 规则与协作文件：`%s/_runtime/plan/`（QUEUE.md、任务管理规程.md、人工处置规则-E1-E5.md）、`%s/_runtime/dispatch/`" % (repo, repo))
    lines.append("- 本提示词托管文件：`%s`" % (slot.get("prompt_file") or ("_runtime/plan/executor-prompts/%s.md" % sid)))
    lines.append("")
    lines.append("## 2. 职责与特点")
    lines.append("- 职责：%s" % (slot.get("duties") or "按工作包执行"))
    lines.append("- 特点 / 边界：%s" % (slot.get("traits") or "—"))
    lines.append("- 调度：%s；节拍：%s" % (slot.get("scheduler") or "—", slot.get("trigger_text") or "—"))
    if slot.get("prompt_source"):
        lines.append("- 流程源文件：`%s`" % slot["prompt_source"])
    lines.append("")
    lines.append("## 3. 外部访问与协作")
    lines.append("- SSH：%s" % (machine.get("ssh_access") or "—"))
    lines.append("- 外网：%s" % (machine.get("public_net") or "—"))
    lines.append("- GitHub：%s" % (machine.get("github_use") or "—"))
    lines.append("")
    lines.append("## 4. 全局红线")
    for ln in (global_rules or "").splitlines():
        ln = ln.strip()
        if ln:
            lines.append("- %s" % ln.lstrip("-• ").strip())
    lines.append("")
    lines.append("## 5. 每轮入口")
    if slot["kind"] == "marvis":
        lines.append('```')
        lines.append('python "%s" "%s/_runtime/skills/v2-worker/scripts/v2_worker.py" status --slot %s --brief'
                     % (_norm(machine.get("python_path") or "python"), repo, agent))
        lines.append('python "%s" "%s/_runtime/skills/v2-worker/scripts/v2_worker.py" next --slot %s'
                     % (_norm(machine.get("python_path") or "python"), repo, agent))
        lines.append('```')
        lines.append("有包则 `start --pkg <包号>` → 按包干活 → `check` → `done`；无包且池无可领则只读退出。")
    elif sid in ENTRY_HINT:
        lines.append(ENTRY_HINT[sid].format(repo=repo))
    else:
        lines.append(slot.get("prompt_source") or "按任务书执行。")
    lines.append("")
    return "\n".join(lines)


def _decorate_slot(conn, raw: dict[str, Any], machines: dict[str, dict[str, Any]], global_rules: str) -> dict[str, Any]:
    slot = dict(raw)
    machine = machines.get(slot.get("machine_id") or "", {})
    slot["machine_name"] = machine.get("name", slot.get("machine_id") or "")
    slot["kind_label"] = KIND_META.get(slot.get("kind") or "", {}).get("label", slot.get("kind") or "")
    slot["generated_prompt"] = build_prompt(slot, machine, global_rules) if machine else ""
    slot["prompt_dirty"] = bool(slot["generated_prompt"]) and slot.get("managed_prompt", "") != slot["generated_prompt"]
    return slot


def get_all(db: Database, settings: Settings) -> dict[str, Any]:
    with db.read() as conn:
        machines_raw = [dict(r) for r in conn.execute("SELECT * FROM executor_machines ORDER BY sort_order, id").fetchall()]
        slots_raw = [dict(r) for r in conn.execute("SELECT * FROM executor_slots ORDER BY sort_order, id").fetchall()]
        g = _global(conn)
    machines = {m["id"]: m for m in machines_raw}
    slots = [_decorate_slot(None, s, machines, g["rules"]) for s in slots_raw]
    rp = _runtime_paths(settings)
    runtime = {k: rp[k] for k in ("dir", "available", "prompt_dir", "snapshot")}
    return {
        "generated_at": _now(),
        "runtime": runtime,
        "global": g,
        "machines": machines_raw,
        "slots": slots,
        "meta": {"kinds": [{"value": k, "label": v["label"]} for k, v in KIND_META.items()],
                 "machine_ids": [m["id"] for m in machines_raw]},
    }


def update_machine(db: Database, actor_id: str, machine_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    data = {k: ("" if v is None else str(v).strip()) for k, v in patch.items() if k in MACHINE_EDITABLE}
    with db.write() as conn:
        if not conn.execute("SELECT 1 FROM executor_machines WHERE id=?", (machine_id,)).fetchone():
            raise S.AppError_("machine_not_found", f"机器不存在：{machine_id}", 404)
        if data:
            sets = ", ".join("%s=?" % k for k in data)
            conn.execute("UPDATE executor_machines SET %s, updated_at=?, updated_by=? WHERE id=?" % sets,
                         [*data.values(), _now(), actor_id, machine_id])
        row = conn.execute("SELECT * FROM executor_machines WHERE id=?", (machine_id,)).fetchone()
        return dict(row)


def update_slot(db: Database, actor_id: str, slot_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    data = {k: ("" if v is None else str(v).strip()) for k, v in patch.items() if k in SLOT_EDITABLE}
    if "machine_id" in data:
        with db.read() as conn:
            if not conn.execute("SELECT 1 FROM executor_machines WHERE id=?", (data["machine_id"],)).fetchone():
                raise S.AppError_("machine_not_found", f"机器不存在：{data['machine_id']}", 422)
    with db.write() as conn:
        if not conn.execute("SELECT 1 FROM executor_slots WHERE id=?", (slot_id,)).fetchone():
            raise S.AppError_("slot_not_found", f"槽位不存在：{slot_id}", 404)
        if data:
            sets = ", ".join("%s=?" % k for k in data)
            conn.execute("UPDATE executor_slots SET %s, updated_at=?, updated_by=? WHERE id=?" % sets,
                         [*data.values(), _now(), actor_id, slot_id])
        row = conn.execute("SELECT * FROM executor_slots WHERE id=?", (slot_id,)).fetchone()
        return dict(row)


def set_global(db: Database, actor_id: str, rules: str) -> dict[str, Any]:
    payload = json.dumps({"rules": (rules or "").strip(), "updated_at": _now(), "updated_by": actor_id}, ensure_ascii=False)
    with db.write() as conn:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (GLOBAL_KEY, payload))
    return {"rules": (rules or "").strip(), "updated_at": _now(), "updated_by": actor_id}


def _load_pair(conn, slot_id: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    srow = conn.execute("SELECT * FROM executor_slots WHERE id=?", (slot_id,)).fetchone()
    if not srow:
        raise S.AppError_("slot_not_found", f"槽位不存在：{slot_id}", 404)
    slot = dict(srow)
    mrow = conn.execute("SELECT * FROM executor_machines WHERE id=?", (slot.get("machine_id") or "",)).fetchone()
    if not mrow:
        raise S.AppError_("machine_not_found", f"槽位 {slot_id} 绑定的机器不存在：{slot.get('machine_id')}", 409)
    g = _global(conn)
    return slot, dict(mrow), g["rules"]


def prompt_preview(db: Database, slot_id: str, settings: Settings) -> dict[str, Any]:
    with db.read() as conn:
        slot, machine, rules = _load_pair(conn, slot_id)
    text = build_prompt(slot, machine, rules)
    rp = _runtime_paths(settings)
    rel = slot.get("prompt_file") or ("_runtime/plan/executor-prompts/%s.md" % slot_id)
    disk_path = Path(rp["dir"]).parent / rel if rp["dir"] else None
    if rp["dir"] and not disk_path:
        disk_path = None
    exists = bool(disk_path and disk_path.is_file())
    return {
        "slot_id": slot_id,
        "text": text,
        "managed_prompt": slot.get("managed_prompt") or "",
        "dirty": text != (slot.get("managed_prompt") or ""),
        "prompt_file": rel,
        "prompt_path": str(disk_path) if disk_path else "",
        "file_exists": exists,
        "updated_at": slot.get("updated_at") or "",
        "updated_by": slot.get("updated_by") or "",
    }


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def write_prompt(db: Database, actor_id: str, slot_id: str, settings: Settings, text: str | None = None) -> dict[str, Any]:
    with db.read() as conn:
        slot, machine, rules = _load_pair(conn, slot_id)
    prompt = (text if text and text.strip() else build_prompt(slot, machine, rules)).rstrip() + "\n"
    now = _now()
    with db.write() as conn:
        conn.execute("UPDATE executor_slots SET managed_prompt=?, updated_at=?, updated_by=? WHERE id=?",
                     (prompt, now, actor_id, slot_id))
        snapshot = {
            "schema": "v2-executor-rules/1",
            "generated_at": now,
            "generated_by": actor_id,
            "global": _global(conn),
            "machines": [dict(r) for r in conn.execute("SELECT * FROM executor_machines ORDER BY sort_order, id").fetchall()],
            "slots": [dict(r) for r in conn.execute("SELECT * FROM executor_slots ORDER BY sort_order, id").fetchall()],
        }
    rel = slot.get("prompt_file") or ("_runtime/plan/executor-prompts/%s.md" % slot_id)
    rp = _runtime_paths(settings)
    file_written, warning = False, ""
    if not rp["available"]:
        warning = "运行态目录不可用（%s），仅保存到数据库；在 TTT 本机运行时可写入文件" % rp["dir"]
    else:
        try:
            disk_path = Path(rp["dir"]).parent / rel
            _atomic_write(disk_path, prompt)
            _atomic_write(Path(rp["snapshot"]), json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n")
            file_written = True
        except OSError as exc:
            warning = "写入文件失败：%s" % exc
    return {
        "slot_id": slot_id,
        "text": prompt,
        "prompt_file": rel,
        "file_written": file_written,
        "warning": warning,
        "updated_at": now,
        "updated_by": actor_id,
    }
