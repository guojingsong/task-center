"""SQLite 访问层：单文件数据库 + WAL + 写串行化。

所有写操作经 ``Database.write()``（进程内 RLock + BEGIN IMMEDIATE），读操作走
``Database.read()``。表结构与 V2 任务中枢的 8 个状态值兼容，便于后续对接。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import domain as D

SCHEMA_VERSION = 6

DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
    id                TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    role              TEXT NOT NULL DEFAULT 'executor',
    kind              TEXT NOT NULL DEFAULT 'ai',
    machine           TEXT NOT NULL DEFAULT '',
    scheduler         TEXT NOT NULL DEFAULT '',
    title             TEXT NOT NULL DEFAULT '',
    note              TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL DEFAULT 'idle',
    current_task_id   TEXT,
    last_heartbeat_at TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mainlines (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    color       TEXT NOT NULL DEFAULT '#3451b2',
    owner       TEXT NOT NULL DEFAULT '',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    archived    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS milestones (
    id          TEXT PRIMARY KEY,
    mainline_id TEXT NOT NULL REFERENCES mainlines(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_milestones_mainline ON milestones(mainline_id);

CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    milestone_id    TEXT NOT NULL REFERENCES milestones(id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'todo',
    category        TEXT NOT NULL DEFAULT 'meta',
    priority        TEXT NOT NULL DEFAULT 'P2',
    assignee        TEXT,
    reviewer        TEXT,
    depends_on      TEXT NOT NULL DEFAULT '[]',
    write_scope     TEXT NOT NULL DEFAULT '[]',
    refs            TEXT NOT NULL DEFAULT '[]',
    tags            TEXT NOT NULL DEFAULT '[]',
    base_commit     TEXT NOT NULL DEFAULT '',
    sla_hours       REAL,
    due_at          TEXT,
    usage           TEXT,
    reap_count      INTEGER NOT NULL DEFAULT 0,
    progress        INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT,
    submitted_at    TEXT,
    accepted_at     TEXT,
    done_at         TEXT,
    last_progress_at TEXT,
    blocked_reason  TEXT NOT NULL DEFAULT '',
    reject_reason   TEXT NOT NULL DEFAULT '',
    sort_order      INTEGER NOT NULL DEFAULT 0,
    version         INTEGER NOT NULL DEFAULT 1,
    source          TEXT NOT NULL DEFAULT 'manual',
    created_at      TEXT NOT NULL,
    created_by      TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_milestone ON tasks(milestone_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(assignee);
-- idx_tasks_category 由 _migrate 在补齐 category 列后创建（旧库此时尚无该列）

CREATE TABLE IF NOT EXISTS subtasks (
    id          TEXT PRIMARY KEY,
    task_id     TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'todo',
    evidence    TEXT NOT NULL DEFAULT '',
    tests       TEXT NOT NULL DEFAULT '',
    done_at     TEXT,
    done_by     TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_subtasks_task ON subtasks(task_id);

CREATE TABLE IF NOT EXISTS events (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    type        TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    task_id     TEXT,
    actor       TEXT NOT NULL DEFAULT 'system',
    from_status TEXT,
    to_status   TEXT,
    message     TEXT NOT NULL DEFAULT '',
    data        TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);

-- 幂等键（P-15 / A4）：同一 key 的重复请求返回原结果而不重复执行
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key        TEXT PRIMARY KEY,
    action     TEXT NOT NULL,
    task_id    TEXT NOT NULL,
    actor      TEXT NOT NULL,
    to_status  TEXT,
    seq        INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_idem_task ON idempotency_keys(task_id);

-- V2 任务中枢对齐（hub sync，schema v4）：任务链接状态 + 中枢事件 / 验收记录去重
CREATE TABLE IF NOT EXISTS hub_links (
    task_id        TEXT PRIMARY KEY,
    hub_id         INTEGER,
    hub_version    INTEGER,
    hub_updated_at TEXT,
    pushed_version INTEGER NOT NULL DEFAULT 0,
    echo_ranges    TEXT NOT NULL DEFAULT '[]',
    last_sync_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hub_seen_events (
    hub_event_id INTEGER PRIMARY KEY,
    task_id      TEXT,
    synced_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hub_seen_acceptances (
    hub_acceptance_id INTEGER PRIMARY KEY,
    task_id           TEXT,
    synced_at         TEXT NOT NULL
);

-- 执行体规则管理（schema v5）：3 台机器 + 9 个槽位的设定、托管提示词
CREATE TABLE IF NOT EXISTS executor_machines (
    id             TEXT PRIMARY KEY,
    code           TEXT NOT NULL DEFAULT '',
    name           TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT '',
    os             TEXT NOT NULL DEFAULT '',
    python_path    TEXT NOT NULL DEFAULT '',
    repo_path      TEXT NOT NULL DEFAULT '',
    shared_dir     TEXT NOT NULL DEFAULT '',
    drive_map      TEXT NOT NULL DEFAULT '',
    ssh_access     TEXT NOT NULL DEFAULT '',
    public_net     TEXT NOT NULL DEFAULT '',
    github_use     TEXT NOT NULL DEFAULT '',
    scheduler_note TEXT NOT NULL DEFAULT '',
    notes          TEXT NOT NULL DEFAULT '',
    sort_order     INTEGER NOT NULL DEFAULT 0,
    updated_at     TEXT NOT NULL DEFAULT '',
    updated_by     TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS executor_slots (
    id             TEXT PRIMARY KEY,
    agent_id       TEXT NOT NULL DEFAULT '',
    name           TEXT NOT NULL,
    machine_id     TEXT NOT NULL,
    kind           TEXT NOT NULL DEFAULT 'workbuddy',
    scheduler      TEXT NOT NULL DEFAULT '',
    trigger_text   TEXT NOT NULL DEFAULT '',
    title          TEXT NOT NULL DEFAULT '',
    duties         TEXT NOT NULL DEFAULT '',
    traits         TEXT NOT NULL DEFAULT '',
    prompt_source  TEXT NOT NULL DEFAULT '',
    prompt_file    TEXT NOT NULL DEFAULT '',
    managed_prompt TEXT NOT NULL DEFAULT '',
    trigger_minutes TEXT NOT NULL DEFAULT '',
    rrule          TEXT NOT NULL DEFAULT '',
    task_count     INTEGER NOT NULL DEFAULT 0,
    schedule_state TEXT NOT NULL DEFAULT '',
    managed_schedule_prompt TEXT NOT NULL DEFAULT '',
    sort_order     INTEGER NOT NULL DEFAULT 0,
    updated_at     TEXT NOT NULL DEFAULT '',
    updated_by     TEXT NOT NULL DEFAULT ''
);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(DDL)
                self._migrate(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """就地把旧库迁到当前版本（按列是否存在判断，幂等）：
        v1 → v2：tasks.category 并按编号回填历史类别；
        v2 → v3：tasks.usage（可选用量 JSON）、tasks.reap_count（显式回收次数）、subtasks.tests（验收测试证据）。
        """
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        if "category" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN category TEXT NOT NULL DEFAULT 'meta'")
            for row in conn.execute("SELECT id FROM tasks").fetchall():
                conn.execute(
                    "UPDATE tasks SET category=? WHERE id=?",
                    (D.infer_category(row["id"]), row["id"]),
                )
        if "usage" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN usage TEXT")
        if "reap_count" not in cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN reap_count INTEGER NOT NULL DEFAULT 0")
        sub_cols = {r["name"] for r in conn.execute("PRAGMA table_info(subtasks)").fetchall()}
        if "tests" not in sub_cols:
            conn.execute("ALTER TABLE subtasks ADD COLUMN tests TEXT NOT NULL DEFAULT ''")
        link_cols = {r["name"] for r in conn.execute("PRAGMA table_info(hub_links)").fetchall()}
        if link_cols and "echo_ranges" not in link_cols:
            conn.execute("ALTER TABLE hub_links ADD COLUMN echo_ranges TEXT NOT NULL DEFAULT '[]'")
        # v5 → v6：执行体槽位补定时任务配置列与定时任务提示词托管列（幂等）
        slot_cols = {r["name"] for r in conn.execute("PRAGMA table_info(executor_slots)").fetchall()}
        for col, ddl in (
            ("trigger_minutes", "TEXT NOT NULL DEFAULT ''"),
            ("rrule", "TEXT NOT NULL DEFAULT ''"),
            ("task_count", "INTEGER NOT NULL DEFAULT 0"),
            ("schedule_state", "TEXT NOT NULL DEFAULT ''"),
            ("managed_schedule_prompt", "TEXT NOT NULL DEFAULT ''"),
        ):
            if slot_cols and col not in slot_cols:
                conn.execute("ALTER TABLE executor_slots ADD COLUMN %s %s" % (col, ddl))
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_category ON tasks(category)")

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=8000")
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
