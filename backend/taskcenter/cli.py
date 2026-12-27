"""taskctl：给执行 AI 用的命令行客户端（仅依赖标准库）。

示例：
  python -m taskcenter.cli work --agent mavis-2
  python -m taskcenter.cli start M2-04 --actor mavis-2 --note "开工"
  python -m taskcenter.cli ac-done M2-04.AC3 --actor mavis-2 --evidence "export.py:170-182"
  python -m taskcenter.cli submit M2-04 --actor mavis-2 --note "三件套已交"
  python -m taskcenter.cli accept M2-04 --actor W2 --note "复跑通过"
  python -m taskcenter.cli done M2-04 --actor W1 --ref "<commit-sha>"

环境变量：
  TASK_CENTER_URL   默认 http://127.0.0.1:8900
  TASK_CENTER_TOKEN 服务端开启令牌时必填（随请求头 X-TC-Token 发送）
  TASK_CENTER_BASIC 经 V2 公网网关访问时的网关凭据 "user:password"（Authorization: Basic）
  TASK_CTL_ACTOR    默认操作者（可被各命令的 --actor 覆盖）
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_URL = os.environ.get("TASK_CENTER_URL", "http://127.0.0.1:8900").rstrip("/")


def _request(method: str, path: str, body: dict[str, Any] | None = None, *, actor: str | None = None, base: str = DEFAULT_URL, token: str | None = None, timeout: float = 20.0) -> Any:
    url = base + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if actor:
        headers["X-Actor"] = actor
    tok = token if token is not None else os.environ.get("TASK_CENTER_TOKEN", "").strip()
    if tok:
        headers["X-TC-Token"] = tok
    basic = os.environ.get("TASK_CENTER_BASIC", "").strip()
    if basic:
        headers["Authorization"] = "Basic " + base64.b64encode(basic.encode("utf-8")).decode("ascii")
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"error": "http_error", "message": raw[:400]}
        raise CliError(exc.code, payload) from None
    except urllib.error.URLError as exc:
        raise CliError(0, {"error": "connection_failed", "message": f"无法连接任务中心 {url}：{exc.reason}"}) from None


class CliError(Exception):
    def __init__(self, status: int, payload: dict[str, Any]):
        super().__init__(payload.get("message", ""))
        self.status = status
        self.payload = payload


def _emit(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _actor(args: argparse.Namespace) -> str | None:
    return getattr(args, "actor", None) or os.environ.get("TASK_CTL_ACTOR") or None


def _print_task(detail: dict[str, Any], brief: bool = False) -> None:
    t = detail["task"]
    print(f"{t['id']}  [{t['status_label']}]  {t['title']}")
    print(f"  类别：{t.get('category_label') or '—'}  负责人：{t['assignee_name'] or '未指派'}  验收人：{t['reviewer_name'] or '未指派'}  优先级：{t['priority_label']}  进度：{t['progress']}%")
    print(f"  里程碑：{detail.get('milestone', {}).get('name', '')}  主线：{detail.get('mainline', {}).get('name', '')}")
    if brief:
        return
    if t.get("description"):
        print("  说明：" + t["description"][:300].replace("\n", " "))
    subs = detail.get("subtasks") or []
    if subs:
        print(f"  验收项（{t['subtask_done']}/{t['subtask_total']}）：")
        for s in subs:
            mark = "[x]" if s["done"] else "[ ]"
            ev = f"  证据：{s['evidence'][:80]}" if s.get("evidence") else ""
            tests = s.get("tests") or None
            ts_txt = f"  测试：{tests.get('cmd', '')[:60]} → exit {tests.get('exit_code')}" if tests else ""
            print(f"    {mark} {s['id']}  {s['title']}{ev}{ts_txt}")
    if t.get("usage"):
        print("  用量（tokens）：" + "  ".join(f"{k}={v}" for k, v in t["usage"].items()))
    acts = t.get("blocked_reason") and f"阻塞原因：{t['blocked_reason']}" or (t.get("reject_reason") and f"退回原因：{t['reject_reason']}" or "")
    if acts:
        print("  " + acts)
    evs = detail.get("events") or []
    if evs:
        print("  最近事件：")
        for e in evs[-5:]:
            print(f"    #{e['seq']} {e['ts'][:19]} {e['actor']}: [{e['type']}] {e.get('message', '')[:100]}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="taskctl", description="V2 任务中心命令行客户端（执行 AI 用）")
    p.add_argument("--url", default=DEFAULT_URL, help="任务中心地址（默认 %(default)s）")
    p.add_argument("--token", default=None, help="访问令牌（默认取 TASK_CENTER_TOKEN）")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--url", default=argparse.SUPPRESS)
        sp.add_argument("--token", default=argparse.SUPPRESS)
        return sp

    sp = add("health", "健康检查")
    sp.set_defaults(fn=lambda a: _emit(_request("GET", "/api/v1/health", base=a.url, token=a.token)))

    sp = add("ready", "就绪探针 /readyz（库可写、broker 就绪、在途请求数；未就绪返回 503 与 failing 列表）")
    sp.set_defaults(fn=lambda a: _emit(_request("GET", "/readyz", base=a.url, token=a.token)))

    sp = add("work", "查看某个执行体的待办（当前 / 就绪 / 等待依赖）")
    sp.add_argument("--agent", required=True)
    sp.set_defaults(fn=lambda a: _emit(_request("GET", f"/api/v1/agents/{a.agent}/work", base=a.url, token=a.token)))

    sp = add("tree", "打印任务树")
    sp.add_argument("--mainline")
    sp.add_argument("--status")
    sp.add_argument("--category", help="按类别筛选：meta / project / tool")
    sp.add_argument("--q")
    sp.add_argument("--json", action="store_true")

    def _tree(a: argparse.Namespace) -> None:
        qs = []
        for k, v in (("mainline", a.mainline), ("status", a.status), ("category", a.category), ("q", a.q)):
            if v:
                qs.append(f"{k}={urllib.request.quote(v)}")
        data = _request("GET", "/api/v1/tree" + ("?" + "&".join(qs) if qs else ""), base=a.url, token=a.token)
        if a.json:
            _emit(data)
            return
        for ml in data["mainlines"]:
            print(f"■ {ml['id']} {ml['name']}  [{ml['progress']}%]  任务 {ml['stats']['total']}")
            for ms in ml["children"]:
                print(f"  ▸ {ms['id']} {ms['name']}  [{ms['progress']}%]")
                for t in ms["children"]:
                    flag = f" 验收项 {t['subtask_done']}/{t['subtask_total']}" if t["subtask_total"] else ""
                    print(f"      {t['id']} [{t['status_label']}·{t.get('category_label', '—')}] {t['title'][:48]}  @{t['assignee'] or '-'}  {t['progress']}%{flag}")

    sp.set_defaults(fn=_tree)

    sp = add("next", "下一任务（确定性排序：优先级 → 依赖数 → 编号，可看并行资格）")
    sp.add_argument("--agent", help="只看该执行体负责的待开始任务")
    sp.add_argument("--all", action="store_true", help="同时打印全部候选")
    sp.add_argument("--json", action="store_true")

    def _next(a: argparse.Namespace) -> None:
        path = "/api/v1/next" + (f"?agent={urllib.request.quote(a.agent)}" if a.agent else "")
        data = _request("GET", path, base=a.url, token=a.token)
        if a.json:
            _emit(data)
            return
        nxt = data.get("next")
        if not nxt:
            print("（没有可开工的任务：待开始且依赖已全部完成）")
            return
        pflag = " [P 可并行]" if nxt.get("parallel") else ""
        print(f"下一任务：{nxt['id']}  [{nxt['status_label']}·{nxt.get('category_label', '—')}]  {nxt['priority_label']}{pflag}  @{nxt.get('assignee') or '未指派'}  {nxt['title']}")
        print(f"  规则：{data.get('rule', '')}  依赖 {nxt.get('depends_on_count', 0)} 条  写范围：{', '.join(nxt.get('write_scope') or []) or '（无）'}")
        if nxt.get("scope_conflicts"):
            for c in nxt["scope_conflicts"]:
                print(f"  与在制任务 {c['task_id']} 写范围重叠：{c['overlaps'][0]['ours']} ↔ {c['overlaps'][0]['theirs']}")
        if a.all:
            for c in data.get("candidates", [])[1:]:
                print(f"  候选：{c['id']}  {c['priority_label']}  依赖 {c['depends_on_count']}  {c['title'][:48]}")

    sp.set_defaults(fn=_next)

    sp = add("tasks", "任务列表")
    sp.add_argument("--agent")
    sp.add_argument("--status")
    sp.add_argument("--category", help="按类别筛选：meta / project / tool")
    sp.add_argument("--q")
    sp.add_argument("--limit", type=int, default=50)

    def _tasks(a: argparse.Namespace) -> None:
        qs = []
        for k, v in (("assignee", a.agent), ("status", a.status), ("category", a.category), ("q", a.q), ("limit", a.limit)):
            if v:
                qs.append(f"{k}={urllib.request.quote(str(v))}")
        data = _request("GET", "/api/v1/tasks?" + "&".join(qs), base=a.url, token=a.token)
        for t in data["items"]:
            print(f"{t['id']:<14} {t['status_label']:<5} {t.get('category_label', '—'):<5} {t['priority_label']:<6} @{t['assignee'] or '-':<8} {t['progress']:>3}%  {t['title'][:60]}")

    sp.set_defaults(fn=_tasks)

    sp = add("category", "修改任务类别（meta 元工具 / project 作业项目 / tool 仓内工具）")
    sp.add_argument("task")
    sp.add_argument("category", choices=["meta", "project", "tool"])
    sp.add_argument("--actor")

    def _set_category(a: argparse.Namespace) -> None:
        detail = _request("PATCH", f"/api/v1/tasks/{a.task}", {"category": a.category}, actor=_actor(a), base=a.url, token=a.token)
        if detail.get("task"):
            _print_task(detail, brief=True)
        else:
            _emit(detail)

    sp.set_defaults(fn=_set_category)

    sp = add("show", "查看任务详情（验收项、事件）")
    sp.add_argument("task")
    sp.add_argument("--json", action="store_true")

    def _show(a: argparse.Namespace) -> None:
        detail = _request("GET", f"/api/v1/tasks/{a.task}", base=a.url, token=a.token)
        if a.json:
            _emit(detail)
        else:
            _print_task(detail)

    sp.set_defaults(fn=_show)

    def _transition(name: str, help_text: str, to: str, need: str | None = None, extra: str | None = None) -> argparse.ArgumentParser:
        sp = add(name, help_text)
        sp.add_argument("task")
        sp.add_argument("--actor")
        sp.add_argument("--note", default="")
        if need:
            sp.add_argument(f"--{need}", required=True)
        if extra:
            sp.add_argument(f"--{extra}", default="")
        sp.add_argument("--expected-version", type=int, help="乐观锁：期望的任务 version（不一致返回 409 version_conflict）")
        sp.add_argument("--idempotency-key", help="幂等键：同一 key 重复提交返回原结果，不重复流转")
        sp.add_argument("--json", action="store_true")

        def fn(a: argparse.Namespace) -> None:
            body: dict[str, Any] = {"to": to, "note": a.note}
            if need:
                body["reason" if need == "reason" else "note"] = getattr(a, need)
            if extra:
                body[extra] = getattr(a, extra)
            if a.expected_version is not None:
                body["expected_version"] = a.expected_version
            if a.idempotency_key:
                body["idempotency_key"] = a.idempotency_key
            detail = _request("POST", f"/api/v1/tasks/{a.task}/transition", body, actor=_actor(a), base=a.url, token=a.token)
            if a.json:
                _emit(detail)
            else:
                _print_task(detail, brief=True)

        sp.set_defaults(fn=fn)
        return sp

    _transition("start", "开始任务 / 恢复 / 返工（todo、blocked、rejected → started）", "started")
    _transition("block", "标记阻塞（必须 --reason）", "blocked", need="reason")
    _transition("submit", "提交验收（全部验收项完成后才允许）", "review")
    _transition("accept", "验收通过（验收人 / 主控）", "accepted")
    _transition("reject", "退回返工（必须 --reason）", "rejected", need="reason")
    _transition("done", "合入完成（accepted → done）", "done", extra="ref")
    _transition("cancel", "取消任务（必须 --reason）", "cancelled", need="reason")

    sp = add("progress", "上报进度（无验收项的任务需 --percent；可附带 --usage 用量）")
    sp.add_argument("task")
    sp.add_argument("--percent", type=int)
    sp.add_argument("--message", default="")
    sp.add_argument("--usage", help="用量，key=value 逗号分隔，如 input_tokens=1200,output_tokens=300；未知字段/负数会被拒绝")
    sp.add_argument("--actor")

    def _progress(a: argparse.Namespace) -> None:
        body: dict[str, Any] = {"percent": a.percent, "message": a.message}
        if a.usage:
            usage: dict[str, int] = {}
            for part in a.usage.replace("，", ",").split(","):
                part = part.strip()
                if not part:
                    continue
                if "=" not in part:
                    raise CliError(0, {"error": "invalid_usage_arg", "message": f"--usage 片段需为 key=value：{part!r}"})
                k, v = part.split("=", 1)
                try:
                    usage[k.strip()] = int(v.strip())
                except ValueError:
                    raise CliError(0, {"error": "invalid_usage_arg", "message": f"--usage 的 {k.strip()} 必须是整数：{v!r}"})
            body["usage"] = usage
        _emit(_request("POST", f"/api/v1/tasks/{a.task}/progress", body, actor=_actor(a), base=a.url, token=a.token))

    sp.set_defaults(fn=_progress)

    sp = add("comment", "追加评论（--ruling 记为裁定 Ruling）")
    sp.add_argument("task")
    sp.add_argument("--message", required=True)
    sp.add_argument("--ruling", action="store_true", help="记为裁定（事件类型 task.ruling）")
    sp.add_argument("--actor")

    def _comment(a: argparse.Namespace) -> None:
        body = {"message": a.message, "kind": "ruling" if a.ruling else "comment"}
        _print_task(_request("POST", f"/api/v1/tasks/{a.task}/comment", body, actor=_actor(a), base=a.url, token=a.token), brief=True)

    sp.set_defaults(fn=_comment)

    sp = add("handoff", "控制权转移（记录 task.handed_off；目标离线只告警不阻止）")
    sp.add_argument("task")
    sp.add_argument("--to", required=True, help="接手执行体")
    sp.add_argument("--reason", required=True, help="转交原因")
    sp.add_argument("--note", default="")
    sp.add_argument("--actor")
    sp.add_argument("--json", action="store_true")

    def _handoff(a: argparse.Namespace) -> None:
        body = {"to": a.to, "reason": a.reason, "note": a.note}
        detail = _request("POST", f"/api/v1/tasks/{a.task}/handoff", body, actor=_actor(a), base=a.url, token=a.token)
        if a.json:
            _emit(detail)
            return
        _print_task(detail, brief=True)
        for w in detail.get("warnings") or []:
            print(f"  ⚠ 告警：{w}（接手执行体当前离线）")

    sp.set_defaults(fn=_handoff)

    sp = add("reap", "显式回收任务（Owner）：释放离线负责人的占卡，幂等且留痕")
    sp.add_argument("task")
    sp.add_argument("--reason", default="")
    sp.add_argument("--force", action="store_true", help="负责人仍在线也强制回收")
    sp.add_argument("--actor")
    sp.add_argument("--json", action="store_true")

    def _reap(a: argparse.Namespace) -> None:
        body: dict[str, Any] = {"reason": a.reason, "force": bool(a.force)}
        detail = _request("POST", f"/api/v1/tasks/{a.task}/reap", body, actor=_actor(a), base=a.url, token=a.token)
        if a.json:
            _emit(detail)
            return
        _print_task(detail, brief=True)
        if detail.get("already"):
            print("  （幂等返回：任务此前已被回收，本次未重复执行）")
        elif detail.get("reaped"):
            print(f"  已回收：负责人已清空、任务回到待开始（reap_count={detail.get('reap_count')}）")

    sp.set_defaults(fn=_reap)

    sp = add("ac-add", "新增验收项")
    sp.add_argument("task")
    sp.add_argument("--title", required=True)
    sp.add_argument("--description", default="")
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _emit(_request("POST", f"/api/v1/tasks/{a.task}/subtasks", {"title": a.title, "description": a.description}, actor=_actor(a), base=a.url, token=a.token)))

    sp = add("ac-done", "完成验收项（证据建议必填；--test-cmd/--test-exit 记录测试证据，退出码非 0 会拒绝）")
    sp.add_argument("subtask")
    sp.add_argument("--evidence", default="")
    sp.add_argument("--note", default="")
    sp.add_argument("--test-cmd", default="", help="验证命令，如 pytest -q")
    sp.add_argument("--test-exit", type=int, default=None, help="验证命令退出码（非 0 会被拒绝：失败不记账）")
    sp.add_argument("--actor")

    def _ac_done(a: argparse.Namespace) -> None:
        body: dict[str, Any] = {"evidence": a.evidence, "note": a.note}
        if a.test_cmd or a.test_exit is not None:
            tests: dict[str, Any] = {}
            if a.test_cmd:
                tests["cmd"] = a.test_cmd
            if a.test_exit is not None:
                tests["exit_code"] = a.test_exit
            body["tests"] = tests
        _print_task(_request("POST", f"/api/v1/subtasks/{a.subtask}/complete", body, actor=_actor(a), base=a.url, token=a.token))

    sp.set_defaults(fn=_ac_done)

    sp = add("ac-reopen", "重开验收项")
    sp.add_argument("subtask")
    sp.add_argument("--note", default="")
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _print_task(_request("POST", f"/api/v1/subtasks/{a.subtask}/reopen", {"note": a.note}, actor=_actor(a), base=a.url, token=a.token)))

    sp = add("heartbeat", "发送心跳（可带当前任务与状态）")
    sp.add_argument("--agent", required=True)
    sp.add_argument("--status", choices=["idle", "busy", "blocked", "offline"])
    sp.add_argument("--task")
    sp.add_argument("--note")
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _emit(_request("POST", f"/api/v1/agents/{a.agent}/heartbeat", {"status": a.status, "current_task_id": a.task, "note": a.note}, actor=_actor(a) or a.agent, base=a.url, token=a.token)))

    sp = add("improvements", "AI 知识改进点（来自 meta/patterns 模式卡的改进点清单与采纳状态）")
    sp.add_argument("--group", choices=["high", "low"], help="high=优先改进(A1~A7)，low=低优先(B1~B3)")
    sp.add_argument("--status", choices=["open", "adopted", "implemented"], help="open=待评估 / adopted=已采纳 / implemented=已落地")
    sp.add_argument("--q", help="关键字（编号 / 标题 / 卡号 / 做法 / 现状 / 建议）")
    sp.add_argument("--json", action="store_true")

    def _improvements(a: argparse.Namespace) -> None:
        qs = []
        for k, v in (("group", a.group), ("status", a.status), ("q", a.q)):
            if v:
                qs.append(f"{k}={urllib.request.quote(v)}")
        data = _request("GET", "/api/v1/improvements" + ("?" + "&".join(qs) if qs else ""), base=a.url, token=a.token)
        if a.json:
            _emit(data)
            return
        s = data.get("summary", {})
        src = data.get("source", {})
        print(f"改进点 {s.get('total', 0)} 条（优先 {s.get('high', 0)} / 低优先 {s.get('low', 0)}）｜已落地 {s.get('implemented', 0)} · 待评估 {s.get('open', 0)}｜引用模式卡 {src.get('cards_used', 0)}/{src.get('cards_total', 0)}（adopted {src.get('cards_adopted', 0)} / verified {src.get('cards_verified', 0)}）")
        for it in data.get("items", []):
            linked = "、".join(t["id"] for t in it.get("linked_tasks") or [])
            tail = f"  任务：{linked}" if linked else ""
            flag = "  [待拍板]" if it.get("decision") else ""
            print(f"  {it['id']}  {it['priority']}  [{it['status_label']}]  {','.join(it.get('cards') or []):<10} {it['title'][:44]}{flag}{tail}")

    sp.set_defaults(fn=_improvements)

    sp = add("improve-task", "把改进点转为任务中心任务（默认落入 MS-IMPROVE 里程碑，幂等）")
    sp.add_argument("improvement", help="改进点编号，如 A3")
    sp.add_argument("--milestone", help="指定里程碑（默认 MS-IMPROVE）")
    sp.add_argument("--assignee")
    sp.add_argument("--reviewer")
    sp.add_argument("--priority", choices=["P0", "P1", "P2", "P3"])
    sp.add_argument("--actor")
    sp.add_argument("--json", action="store_true")

    def _improve_task(a: argparse.Namespace) -> None:
        body: dict[str, Any] = {}
        if a.milestone:
            body["milestone_id"] = a.milestone
        if a.assignee:
            body["assignee"] = a.assignee
        if a.reviewer:
            body["reviewer"] = a.reviewer
        if a.priority:
            body["priority"] = a.priority
        res = _request("POST", f"/api/v1/improvements/{urllib.request.quote(a.improvement)}/task", body, actor=_actor(a), base=a.url, token=a.token)
        if a.json:
            _emit(res)
            return
        t = res.get("task", {})
        print(("已创建" if res.get("created") else "已存在（幂等返回）") + f"：{t.get('id')}  [{t.get('status_label')}]  {t.get('title')}  @{t.get('assignee') or '未指派'}")

    sp.set_defaults(fn=_improve_task)

    sp = add("sync-hub", "V2 中枢对齐：默认触发一次双向同步（拉取中枢任务/状态/事件/验收 + 回写本地新建/修改）；--status 只看状态")
    sp.add_argument("--status", action="store_true", help="只查看对齐状态与上次同步摘要")
    sp.add_argument("--actor", help="触发身份（需 owner，默认 TASK_CTL_ACTOR）")
    sp.add_argument("--json", action="store_true")

    def _sync_hub(a: argparse.Namespace) -> None:
        if a.status:
            data = _request("GET", "/api/v1/hub/sync", base=a.url, token=a.token)
            if a.json:
                _emit(data)
                return
            print(f"V2 中枢对齐：{'已配置' if data.get('configured') else '未配置'}  {data.get('hub_url') or '—'}  身份 {data.get('actor')}  周期 {data.get('interval_s')}s  鉴权 {data.get('auth_mode')}")
            print(f"  任务 {data.get('tasks')} 条 ｜ 已对齐链接 {data.get('links')} ｜ 未链接 {data.get('unlinked_tasks')} ｜ 导入基线 {data.get('v2_import_at') or '—'}")
            last = data.get("last_sync") or {}
            if last:
                pulled, pushed = last.get("pulled") or {}, last.get("pushed") or {}
                print(f"  上次同步 {last.get('synced_at')}：拉取 新建 {pulled.get('created', 0)} / 更新 {pulled.get('updated', 0)} / 事件 {pulled.get('events', 0)} / 验收 {pulled.get('acceptances', 0)}；推送 新建 {pushed.get('created', 0)} / 更新 {pushed.get('updated', 0)}；告警 {len(last.get('warnings') or [])}")
            return
        data = _request("POST", "/api/v1/hub/sync", {}, actor=_actor(a), base=a.url, token=a.token)
        if a.json:
            _emit(data)
            return
        pulled, pushed = data.get("pulled") or {}, data.get("pushed") or {}
        print(f"V2 中枢对齐完成（{data.get('synced_at')}）｜中枢 {data.get('hub_tasks')} 条 · 本地 {data.get('local_tasks')} 条 · 链接 {data.get('links')}")
        print(f"  拉取：新建 {pulled.get('created', 0)}（{', '.join(pulled.get('created_keys') or []) or '—'}）；更新 {pulled.get('updated', 0)}；事件 {pulled.get('events', 0)}；验收 {pulled.get('acceptances', 0)}")
        print(f"  推送：新建 {pushed.get('created', 0)}；更新 {pushed.get('updated', 0)}（{', '.join(pushed.get('keys') or []) or '—'}）")
        for w in (data.get("warnings") or [])[:8]:
            print(f"  ⚠ {w.get('key')} {w.get('action')}: {w.get('error')} {w.get('message') or ''}")

    sp.set_defaults(fn=_sync_hub)

    sp = add("agents", "执行体列表")
    sp.set_defaults(fn=lambda a: _emit(_request("GET", "/api/v1/agents", base=a.url, token=a.token)))

    sp = add("events", "最近事件")
    sp.add_argument("--after", type=int, default=0)
    sp.add_argument("--limit", type=int, default=30)
    sp.set_defaults(fn=lambda a: _emit(_request("GET", f"/api/v1/events?after_seq={a.after}&limit={a.limit}", base=a.url, token=a.token)))

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.fn(args)
        return 0
    except CliError as exc:
        payload = exc.payload
        print(f"[{payload.get('error', 'error')}] {payload.get('message', '')}", file=sys.stderr)
        if payload.get("detail"):
            print(json.dumps(payload["detail"], ensure_ascii=False), file=sys.stderr)
        return 2 if exc.status == 0 else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
