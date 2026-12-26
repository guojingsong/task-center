"""AI 知识改进点（/api/v1/improvements）：目录快照、筛选、卡片元信息、关联任务与幂等转任务。"""
from __future__ import annotations

from conftest import OWNER, M1


def test_improvements_catalog_shape_and_summary(client):
    r = client.get("/api/v1/improvements")
    assert r.status_code == 200, r.text
    d = r.json()
    items = d["items"]
    ids = [it["id"] for it in items]
    assert ids == ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "B1", "B2", "B3"]
    s = d["summary"]
    assert s["total"] == 10 and s["high"] == 7 and s["low"] == 3
    # 第二批落地后：8 条 implemented（A1/A2/A3/A5/A6/A7/B1/B3）、1 条 adopted（A4 实施中）、1 条 open（B2）
    assert s["implemented"] == 8 and s["adopted"] == 1 and s["open"] == 1
    assert s["linked"] == 0 and s["decision_required"] == 2  # A3 口径说明 + A4 身份边界待拍板
    src = d["source"]
    assert src["cards_total"] == 84 and src["cards_adopted"] == 7 and src["cards_verified"] == 77
    assert src["cards_used"] == 11 and "P-68" in src["cards_used_list"]
    assert d["generated_at"]

    by_id = {it["id"]: it for it in items}
    a1 = by_id["A1"]
    assert a1["status"] == "implemented" and a1["status_label"] == "已落地"
    assert a1["cards"] == ["P-68"] and a1["card_meta"][0]["no"] == "P-68"
    assert a1["card_meta"][0]["card_status"] == "verified"
    assert a1["card_meta"][0]["v2_landing"].startswith("RS")
    assert a1["card_meta"][0]["file"].startswith("meta/patterns/P-68-")
    assert a1["implemented"]["summary"] and a1["implemented"]["api"]
    assert a1["linked_tasks"] == []
    # A3 引用两张卡且有待拍板说明；A7 的 P-04 是 adopted 卡
    assert [c["no"] for c in by_id["A3"]["card_meta"]] == ["P-77", "P-19"]
    assert by_id["A3"]["decision"]
    assert by_id["A7"]["card_meta"][0]["card_status"] == "adopted"
    # 所有条目都带展示字段
    for it in items:
        for key in ("priority_label", "priority_color", "group_label", "category_label", "status_color", "approach", "current", "suggestion"):
            assert it[key], (it["id"], key)

    # 已对齐说明与使用方式、正式流程待确认标记
    assert len(d["aligned"]) == 5
    assert any("pattern_index" in u for u in d["usage"])
    assert d["process"]["formal_upgrade_pending"] is True
    assert [g["value"] for g in d["groups"]] == ["high", "low"]
    assert [s["value"] for s in d["statuses"]] == ["open", "adopted", "implemented"]


def test_improvements_filters_and_errors(client):
    low = client.get("/api/v1/improvements?group=low").json()
    assert [it["id"] for it in low["items"]] == ["B1", "B2", "B3"]
    assert low["summary"]["filtered"] == 3 and low["summary"]["total"] == 10

    impl = client.get("/api/v1/improvements?status=implemented").json()
    assert [it["id"] for it in impl["items"]] == ["A1", "A2", "A3", "A5", "A6", "A7", "B1", "B3"]
    adopted = client.get("/api/v1/improvements?status=adopted").json()
    assert [it["id"] for it in adopted["items"]] == ["A4"] and adopted["items"][0]["decision"]
    still_open = client.get("/api/v1/improvements?status=open").json()
    assert [it["id"] for it in still_open["items"]] == ["B2"]

    by_q = client.get("/api/v1/improvements?q=P-68").json()
    assert [it["id"] for it in by_q["items"]] == ["A1"]
    by_title = client.get("/api/v1/improvements?q=handoff").json()
    assert [it["id"] for it in by_title["items"]] == ["A5"]

    assert client.get("/api/v1/improvements?status=nope").status_code == 422
    assert client.get("/api/v1/improvements?group=nope").status_code == 422

    single = client.get("/api/v1/improvements/a1")
    assert single.status_code == 200 and single.json()["id"] == "A1"
    nf = client.get("/api/v1/improvements/ZZ")
    assert nf.status_code == 404 and nf.json()["error"] == "improvement_not_found"


def test_improvement_to_task_creates_links_and_is_idempotent(client, app):
    # 非 Owner 不能建任务（沿用 create_task 的权限门）
    r = client.post("/api/v1/improvements/A3/task", json={}, headers=M1)
    assert r.status_code == 403

    r = client.post("/api/v1/improvements/A3/task", json={}, headers=OWNER)
    assert r.status_code == 201, r.text
    res = r.json()
    assert res["created"] is True
    t = res["task"]
    assert t["title"].startswith("A3 ")
    assert t["tags"] == ["improvement", "A3"] and t["refs"] == ["P-77", "P-19"]
    assert t["category"] == "tool" and t["priority"] == "P1"
    # 默认落入自动创建的 MS-IMPROVE 里程碑（挂在现有主线 ML-T 下）
    assert t["milestone_id"] == "MS-IMPROVE"
    assert "待拍板" in t["description"] and "P-77" in t["description"]
    assert [x["id"] for x in res["improvement"]["linked_tasks"]] == [t["id"]]

    # 幂等：再次调用返回既有任务（200 / created=false），不产生新任务
    r2 = client.post("/api/v1/improvements/A3/task", json={}, headers=OWNER)
    assert r2.status_code == 200
    res2 = r2.json()
    assert res2["created"] is False and res2["task"]["id"] == t["id"]
    all_tasks = client.get("/api/v1/tasks?limit=100").json()["items"]
    assert [x["id"] for x in all_tasks].count(t["id"]) == 1 and len(all_tasks) == 1

    # 目录接口同步反映关联与计数
    d = client.get("/api/v1/improvements?status=implemented").json()
    a3 = next(it for it in d["items"] if it["id"] == "A3")
    assert [x["id"] for x in a3["linked_tasks"]] == [t["id"]]
    assert d["summary"]["linked"] == 1

    # 指定里程碑与负责人 / 优先级覆盖；低优先默认 P2
    r3 = client.post("/api/v1/improvements/B1/task", json={"milestone_id": "MS-T", "assignee": "mavis-2", "reviewer": "W2", "priority": "P3"}, headers=OWNER)
    assert r3.status_code == 201, r3.text
    t3 = r3.json()["task"]
    assert t3["milestone_id"] == "MS-T" and t3["assignee"] == "mavis-2" and t3["reviewer"] == "W2" and t3["priority"] == "P3"

    nf = client.post("/api/v1/improvements/ZZ/task", json={}, headers=OWNER)
    assert nf.status_code == 404 and nf.json()["error"] == "improvement_not_found"
