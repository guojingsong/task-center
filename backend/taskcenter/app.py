"""FastAPI 应用：REST 接口 + SSE 实时流 + 前端静态托管。

启动：uvicorn taskcenter.app:create_app --factory --app-dir backend --port 8900
或：python scripts/start.py
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, domain as D, service as S
from .broker import EventBroker
from .config import Settings
from .db import Database
from .schemas import (
    AgentRegister,
    CommentBody,
    HeartbeatBody,
    MainlineCreate,
    MainlinePatch,
    MilestoneCreate,
    MilestonePatch,
    ProgressBody,
    SubtaskCreate,
    SubtaskDone,
    SubtaskPatch,
    SubtaskReopen,
    TaskCreate,
    TaskPatch,
    TransitionBody,
)

HTTP_ERROR_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
}


def _actor(request: Request, body_actor: str | None) -> str | None:
    value = (request.headers.get("x-actor") or body_actor or "").strip()
    return value or None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = Database(settings.db_path)
    broker = EventBroker()
    # 导入器或上一次进程写入的事件不会经过本进程 publish；
    # 启动时把游标对齐到库内最大 seq，保证 hello 事件与增量轮询口径一致。
    with db.read() as _conn:
        _row = _conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM events").fetchone()
        broker.last_seq = int(_row["m"] if _row else 0)

    app = FastAPI(
        title="V2 任务中心 API（Task Center）",
        description=(
            "主线 → 里程碑 → 任务 → 验收项 四级任务树；状态机驱动的流转；"
            "执行 AI 通过 REST 实时上报，看板经 SSE 实时刷新。\n\n"
            "写操作需带 `X-Actor` 请求头（或 body.actor），取值来自已登记执行体；"
            "若服务端配置了 `TASK_CENTER_TOKEN`，还需 `X-TC-Token: <token>`（或 `Authorization: Bearer <token>`）。"
        ),
        version=__version__,
        # 自建 Swagger 页面：openapi.json 用相对地址，挂在 V2 网关 /p/taskcenter/ 子路径下也能加载
        docs_url=None,
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    @app.get("/api/docs", include_in_schema=False)
    async def swagger_docs() -> Any:
        return get_swagger_ui_html(openapi_url="openapi.json", title="V2 任务中心 API 文档")
    app.state.settings = settings
    app.state.db = db
    app.state.broker = broker

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------ 异常处理 ------------------------------
    @app.exception_handler(D.AppError)
    async def _app_error(_: Request, exc: D.AppError) -> JSONResponse:
        payload: dict[str, Any] = {"error": exc.code, "message": exc.message}
        if exc.detail is not None:
            payload["detail"] = exc.detail
        return JSONResponse(payload, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errs = []
        for e in exc.errors():
            loc = ".".join(str(x) for x in e.get("loc", []) if x != "body")
            errs.append({"field": loc, "message": e.get("msg", "")})
        first = errs[0] if errs else {"field": "", "message": "参数校验失败"}
        msg = f"{first['field']}: {first['message']}" if first["field"] else first["message"]
        return JSONResponse({"error": "validation_error", "message": msg, "details": errs}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
        code = HTTP_ERROR_CODES.get(exc.status_code, "http_error")
        if exc.status_code == 404:
            code, detail = "not_found", detail or "资源不存在"
        return JSONResponse({"error": code, "message": detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    # ------------------------------ 认证 ------------------------------
    async def require_token(request: Request, token: str | None = Query(default=None)) -> None:
        if not settings.token:
            return
        if request.url.path == "/api/v1/health":
            return
        header = request.headers.get("authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not supplied:
            # X-TC-Token：专用于经 V2 公网网关转发（网关只允许 Authorization: Basic，不能占用）
            supplied = (
                request.headers.get("x-tc-token", "").strip()
                or request.headers.get("x-hub-token", "").strip()
                or (token or "").strip()
            )
        if supplied != settings.token:
            raise HTTPException(status_code=401, detail="缺少或错误的访问令牌（X-TC-Token 或 Authorization: Bearer <token>）", headers={"WWW-Authenticate": "Bearer"})

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])

    # ------------------------------ 基础读接口 ------------------------------
    @router.get("/health", summary="健康检查")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "v2-task-center",
            "version": __version__,
            "time": S.now_iso(),
            "db": settings.db_path,
            "auth_required": bool(settings.token),
            "sse_subscribers": broker.subscriber_count,
            "last_seq": broker.last_seq,
        }

    @router.get("/meta", summary="元信息：状态、优先级、状态机、角色、事件类型")
    async def meta() -> dict[str, Any]:
        return S.get_meta(settings)

    @router.get("/tree", summary="任务树：主线 → 里程碑 → 任务 → 验收项")
    async def tree(
        status: str | None = None,
        assignee: str | None = None,
        mainline: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        return S.get_tree(db, status=status, assignee=assignee, mainline_id=mainline, q=q)

    @router.get("/summary", summary="总览：状态计数、完成率、执行体在线数、风险项")
    async def summary() -> dict[str, Any]:
        return S.summary(db, settings)

    @router.get("/events", summary="全局事件流（增量轮询，亦作为 SSE 的降级通道）")
    async def events(
        after_seq: int = 0,
        limit: int = 100,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        return S.list_events(db, after_seq=after_seq, limit=limit, task_id=task_id)

    @router.get("/stream", summary="SSE 实时事件流（text/event-stream）")
    async def stream(request: Request) -> StreamingResponse:
        async def gen():
            q = broker.subscribe()
            try:
                yield "retry: 3000\n\n"
                yield f"event: hello\ndata: {json.dumps({'seq': broker.last_seq, 'ts': S.now_iso()}, ensure_ascii=False)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    if "seq" in item:
                        yield f"id: {item['seq']}\nevent: task_event\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
                    else:
                        kind = item.get("type", "message")
                        yield f"event: {kind}\ndata: {json.dumps(item.get('data', {}), ensure_ascii=False)}\n\n"
            except asyncio.CancelledError:
                raise
            finally:
                broker.unsubscribe(q)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    # ------------------------------ 任务 ------------------------------
    @router.get("/tasks", summary="任务平铺列表（支持筛选与分页）")
    async def list_tasks(
        status: str | None = None,
        assignee: str | None = None,
        mainline: str | None = None,
        milestone: str | None = None,
        q: str | None = None,
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return S.list_tasks(db, status=status, assignee=assignee, mainline_id=mainline, milestone_id=milestone, q=q, limit=limit, offset=offset)

    @router.post("/tasks", status_code=201, summary="新建任务（可同时给出验收项）")
    async def create_task(request: Request, body: TaskCreate) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        data["subtasks"] = [s.model_dump() for s in body.subtasks]
        return S.create_task(db, broker, actor, **data)

    @router.get("/tasks/{task_id}", summary="任务详情（验收项、依赖、事件时间线）")
    async def get_task(task_id: str) -> dict[str, Any]:
        return S.get_task_detail(db, task_id)

    @router.patch("/tasks/{task_id}", summary="修改任务定义（仅主控 / Owner）")
    async def patch_task(task_id: str, request: Request, body: TaskPatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_task(db, broker, actor, task_id, patch)

    @router.post("/tasks/{task_id}/transition", summary="状态流转（唯一改状态的入口）")
    async def transition(task_id: str, request: Request, body: TransitionBody) -> dict[str, Any]:
        return S.transition_task(
            db, broker, task_id, to=body.to, actor_id=_actor(request, body.actor), note=body.note, reason=body.reason, ref=body.ref
        )

    @router.post("/tasks/{task_id}/progress", summary="上报进度（执行体）")
    async def progress(task_id: str, request: Request, body: ProgressBody) -> dict[str, Any]:
        return S.progress_task(
            db, broker, task_id, actor_id=_actor(request, body.actor), percent=body.percent, message=body.message
        )

    @router.post("/tasks/{task_id}/comment", summary="追加评论")
    async def comment(task_id: str, request: Request, body: CommentBody) -> dict[str, Any]:
        return S.comment_task(db, broker, task_id, actor_id=_actor(request, body.actor), message=body.message)

    @router.get("/tasks/{task_id}/events", summary="任务事件时间线")
    async def task_events(task_id: str, limit: int = Query(default=200, ge=1, le=500)) -> dict[str, Any]:
        return S.get_task_events(db, task_id, limit=limit)

    # ------------------------------ 验收项（子任务） ------------------------------
    @router.post("/tasks/{task_id}/subtasks", status_code=201, summary="新增验收项")
    async def add_subtask(task_id: str, request: Request, body: SubtaskCreate) -> dict[str, Any]:
        return S.add_subtask(db, broker, task_id, actor_id=_actor(request, body.actor), title=body.title, description=body.description)

    @router.patch("/subtasks/{subtask_id}", summary="修改验收项")
    async def patch_subtask(subtask_id: str, request: Request, body: SubtaskPatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_subtask(db, broker, subtask_id, actor_id=actor, title=patch.get("title"), description=patch.get("description"))

    @router.delete("/subtasks/{subtask_id}", summary="删除验收项")
    async def remove_subtask(subtask_id: str, request: Request) -> dict[str, Any]:
        actor = _actor(request, None)
        return S.delete_subtask(db, broker, subtask_id, actor_id=actor)

    @router.post("/subtasks/{subtask_id}/complete", summary="完成验收项（可附证据 file:line / 测试 id）")
    async def complete_subtask(subtask_id: str, request: Request, body: SubtaskDone) -> dict[str, Any]:
        return S.set_subtask_done(db, broker, subtask_id, actor_id=_actor(request, body.actor), done=True, evidence=body.evidence, note=body.note)

    @router.post("/subtasks/{subtask_id}/reopen", summary="重开验收项")
    async def reopen_subtask(subtask_id: str, request: Request, body: SubtaskReopen) -> dict[str, Any]:
        return S.set_subtask_done(db, broker, subtask_id, actor_id=_actor(request, body.actor), done=False, note=body.note)

    # ------------------------------ 主线 / 里程碑 ------------------------------
    @router.post("/mainlines", status_code=201, summary="新建主线（主控 / Owner）")
    async def create_mainline(request: Request, body: MainlineCreate) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        return S.create_mainline(db, broker, actor, **data)

    @router.patch("/mainlines/{mainline_id}", summary="修改主线（主控 / Owner）")
    async def patch_mainline(mainline_id: str, request: Request, body: MainlinePatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_mainline(db, broker, actor, mainline_id, **patch)

    @router.post("/milestones", status_code=201, summary="新建里程碑（主控 / Owner）")
    async def create_milestone(request: Request, body: MilestoneCreate) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        return S.create_milestone(db, broker, actor, **data)

    @router.patch("/milestones/{milestone_id}", summary="修改里程碑（主控 / Owner）")
    async def patch_milestone(milestone_id: str, request: Request, body: MilestonePatch) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        actor = _actor(request, patch.pop("actor", None))
        return S.update_milestone(db, broker, actor, milestone_id, **patch)

    # ------------------------------ 执行体 ------------------------------
    @router.get("/agents", summary="执行体列表（含在线判定）")
    async def agents() -> dict[str, Any]:
        items = S.list_agents(db, settings)
        return {"generated_at": S.now_iso(), "heartbeat_ttl_s": settings.heartbeat_ttl, "online": sum(1 for a in items if a["online"]), "total": len(items), "items": items}

    @router.post("/agents", status_code=201, summary="登记 / 更新执行体（主控 / Owner）")
    async def register_agent(request: Request, body: AgentRegister) -> dict[str, Any]:
        data = body.model_dump()
        actor = _actor(request, data.pop("actor", None))
        return S.register_agent(db, broker, actor, **data)

    @router.post("/agents/{agent_id}/heartbeat", summary="执行体心跳（可同时上报当前任务）")
    async def agent_heartbeat(agent_id: str, request: Request, body: HeartbeatBody) -> dict[str, Any]:
        return S.heartbeat(
            db, broker, agent_id, actor_id=_actor(request, body.actor), status=body.status,
            current_task_id=body.current_task_id, note=body.note, settings=settings,
        )

    @router.get("/agents/{agent_id}/work", summary="执行体自助取活：当前 / 就绪 / 等待依赖")
    async def agent_work(agent_id: str) -> dict[str, Any]:
        return S.get_agent_work(db, agent_id, settings)

    app.include_router(router)

    # ------------------------------ 前端静态托管（SPA） ------------------------------
    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str) -> Any:
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse({"error": "not_found", "message": f"接口不存在：/{full_path}"}, status_code=404)
        base = Path(settings.web_dist).resolve()
        index = base / "index.html"
        if full_path:
            target = (base / full_path).resolve()
            try:
                inside = target == base or base in target.parents
            except Exception:
                inside = False
            if inside and target.is_file():
                return FileResponse(target)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(
            {
                "service": "v2-task-center",
                "version": __version__,
                "message": "前端尚未构建：请在 web/ 下执行构建，或直接访问 /api/docs 查看接口文档。",
                "docs": "/api/docs",
            }
        )

    return app


def _default_app() -> FastAPI:  # pragma: no cover - 供 uvicorn 字符串导入
    return create_app()
