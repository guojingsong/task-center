"""pytest 公共夹具：临时数据库 + 已登记执行体 + 基础主线/里程碑。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from taskcenter import service as S  # noqa: E402
from taskcenter.app import create_app  # noqa: E402
from taskcenter.config import Settings  # noqa: E402
from taskcenter.seed import seed_agents  # noqa: E402

OWNER = {"X-Actor": "W1"}
REVIEWER = {"X-Actor": "W2"}
M1 = {"X-Actor": "mavis-1"}
M2 = {"X-Actor": "mavis-2"}
M3 = {"X-Actor": "mavis-3"}


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=str(tmp_path / "taskcenter-test.db"), token="", heartbeat_ttl=180, web_dist=str(tmp_path / "no-dist"))


@pytest.fixture()
def app(settings: Settings):
    application = create_app(settings)
    db, broker = application.state.db, application.state.broker
    seed_agents(db, broker)
    S.create_mainline(db, broker, "W1", id="ML-T", name="测试主线", description="测试用", color="#3451b2", owner="W1")
    S.create_milestone(db, broker, "W1", id="MS-T", mainline_id="ML-T", name="测试里程碑", description="测试用")
    return application


@pytest.fixture()
def client(app):
    return TestClient(app)


@pytest.fixture()
def task_payload():
    return {
        "id": "T-100",
        "milestone_id": "MS-T",
        "title": "示例任务：实现验收流程",
        "description": "覆盖开始、验收项、提交、验收、合入全流程",
        "assignee": "mavis-1",
        "reviewer": "W2",
        "priority": "P1",
        "depends_on": [],
        # 默认留空：同一用例里多个任务共用该夹具且在同一里程碑，写范围重叠会被 scope_conflict 门拦下；
        # 写范围相关用例在 tests/test_next_scope.py 里显式给值。
        "write_scope": [],
        "refs": ["P-01"],
        "sla_hours": 8,
        "subtasks": [
            {"title": "实现主流程", "description": "核心逻辑"},
            {"title": "补充单元测试", "description": "pytest"},
        ],
    }


@pytest.fixture()
def task(client, task_payload):
    resp = client.post("/api/v1/tasks", json=task_payload, headers=OWNER)
    assert resp.status_code == 201, resp.text
    return resp.json()["task"]
