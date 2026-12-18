"""四个端点的接口测试。

本地跑：  pytest -q
"""
import importlib
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # 每个用例一个独立的库，互不干扰
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    sys.modules.pop("main", None)
    main = importlib.import_module("main")
    main.init_db()
    with TestClient(main.app) as c:
        yield c
    sys.modules.pop("main", None)


def new_code(client) -> str:
    r = client.post("/api/code")
    assert r.status_code == 201
    return r.json()["code"]


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_code_shape(client):
    code = new_code(client)
    assert len(code) == 9 and code[4] == "-"
    allowed = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789-")
    assert set(code) <= allowed


def test_codes_are_unique(client):
    codes = {new_code(client) for _ in range(5)}
    assert len(codes) == 5


def test_put_then_get(client):
    code = new_code(client)
    r = client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    days = client.get(f"/api/moods/{code}").json()["days"]
    assert days["2026-12-18"]["tone"] == "tired"
    assert days["2026-12-18"]["at"]


def test_overwrite_same_day(client):
    code = new_code(client)
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "praise"})

    days = client.get(f"/api/moods/{code}").json()["days"]
    assert len(days) == 1
    assert days["2026-12-18"]["tone"] == "praise"


def test_many_days(client):
    code = new_code(client)
    for d, t in [
        ("2026-12-16", "tired"),
        ("2026-12-17", "wronged"),
        ("2026-12-18", "praise"),
    ]:
        client.put(f"/api/moods/{code}", json={"day": d, "tone": t})
    days = client.get(f"/api/moods/{code}").json()["days"]
    assert len(days) == 3
    assert days["2026-12-17"]["tone"] == "wronged"


def test_bad_tone_rejected(client):
    code = new_code(client)
    r = client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "angry"})
    assert r.status_code == 422


def test_bad_day_rejected(client):
    code = new_code(client)
    r = client.put(f"/api/moods/{code}", json={"day": "12/18/2026", "tone": "tired"})
    assert r.status_code == 422


def test_unknown_code_404(client):
    assert client.get("/api/moods/ZZZZ-ZZZZ").status_code == 404
    r = client.put("/api/moods/ZZZZ-ZZZZ", json={"day": "2026-12-18", "tone": "tired"})
    assert r.status_code == 404
    assert client.delete("/api/moods/ZZZZ-ZZZZ").status_code == 404


def test_clear(client):
    code = new_code(client)
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    assert client.delete(f"/api/moods/{code}").status_code == 200
    assert client.get(f"/api/moods/{code}").json()["days"] == {}


def test_two_codes_isolated(client):
    a, b = new_code(client), new_code(client)
    client.put(f"/api/moods/{a}", json={"day": "2026-12-18", "tone": "tired"})
    assert client.get(f"/api/moods/{b}").json()["days"] == {}
    assert client.get(f"/api/moods/{a}").json()["days"]


def test_write_is_idempotent(client):
    """同一天写三次同样的内容，仍只有一条。"""
    code = new_code(client)
    for _ in range(3):
        client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    assert len(client.get(f"/api/moods/{code}").json()["days"]) == 1
