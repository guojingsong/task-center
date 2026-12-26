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
    print(f"  负责人：{t['assignee_name'] or '未指派'}  验收人：{t['reviewer_name'] or '未指派'}  优先级：{t['priority_label']}  进度：{t['progress']}%")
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
            print(f"    {mark} {s['id']}  {s['title']}{ev}")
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

    sp = add("work", "查看某个执行体的待办（当前 / 就绪 / 等待依赖）")
    sp.add_argument("--agent", required=True)
    sp.set_defaults(fn=lambda a: _emit(_request("GET", f"/api/v1/agents/{a.agent}/work", base=a.url, token=a.token)))

    sp = add("tree", "打印任务树")
    sp.add_argument("--mainline")
    sp.add_argument("--status")
    sp.add_argument("--q")
    sp.add_argument("--json", action="store_true")

    def _tree(a: argparse.Namespace) -> None:
        qs = []
        for k, v in (("mainline", a.mainline), ("status", a.status), ("q", a.q)):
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
                    print(f"      {t['id']} [{t['status_label']}] {t['title'][:48]}  @{t['assignee'] or '-'}  {t['progress']}%{flag}")

    sp.set_defaults(fn=_tree)

    sp = add("tasks", "任务列表")
    sp.add_argument("--agent")
    sp.add_argument("--status")
    sp.add_argument("--q")
    sp.add_argument("--limit", type=int, default=50)

    def _tasks(a: argparse.Namespace) -> None:
        qs = []
        for k, v in (("assignee", a.agent), ("status", a.status), ("q", a.q), ("limit", a.limit)):
            if v:
                qs.append(f"{k}={urllib.request.quote(str(v))}")
        data = _request("GET", "/api/v1/tasks?" + "&".join(qs), base=a.url, token=a.token)
        for t in data["items"]:
            print(f"{t['id']:<14} {t['status_label']:<5} {t['priority_label']:<6} @{t['assignee'] or '-':<8} {t['progress']:>3}%  {t['title'][:60]}")

    sp.set_defaults(fn=_tasks)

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
        sp.add_argument("--json", action="store_true")

        def fn(a: argparse.Namespace) -> None:
            body: dict[str, Any] = {"to": to, "note": a.note}
            if need:
                body["reason" if need == "reason" else "note"] = getattr(a, need)
            if extra:
                body[extra] = getattr(a, extra)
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

    sp = add("progress", "上报进度（无验收项的任务需 --percent）")
    sp.add_argument("task")
    sp.add_argument("--percent", type=int)
    sp.add_argument("--message", default="")
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _emit(_request("POST", f"/api/v1/tasks/{a.task}/progress", {"percent": a.percent, "message": a.message}, actor=_actor(a), base=a.url, token=a.token)))

    sp = add("comment", "追加评论")
    sp.add_argument("task")
    sp.add_argument("--message", required=True)
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _print_task(_request("POST", f"/api/v1/tasks/{a.task}/comment", {"message": a.message}, actor=_actor(a), base=a.url, token=a.token), brief=True))

    sp = add("ac-add", "新增验收项")
    sp.add_argument("task")
    sp.add_argument("--title", required=True)
    sp.add_argument("--description", default="")
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _emit(_request("POST", f"/api/v1/tasks/{a.task}/subtasks", {"title": a.title, "description": a.description}, actor=_actor(a), base=a.url, token=a.token)))

    sp = add("ac-done", "完成验收项")
    sp.add_argument("subtask")
    sp.add_argument("--evidence", default="")
    sp.add_argument("--note", default="")
    sp.add_argument("--actor")
    sp.set_defaults(fn=lambda a: _print_task(_request("POST", f"/api/v1/subtasks/{a.subtask}/complete", {"evidence": a.evidence, "note": a.note}, actor=_actor(a), base=a.url, token=a.token)))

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
