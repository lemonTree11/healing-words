"""留一句给你 · 心情记录后端

只有四个端点：新建同步码、读、写、清空。
只存「哪天 + 哪种情绪」，不存任何文字。
"""
import os
import sqlite3
import secrets
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# ---------------- 配置 ----------------
# 同步码字符集：去掉容易手抄错的 I O 0 1
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def db_path() -> str:
    return os.getenv("DB_PATH", "heal.db")


def allow_origins() -> list[str]:
    raw = os.getenv("ALLOW_ORIGINS", "*")
    return [o.strip() for o in raw.split(",") if o.strip()]


app = FastAPI(title="留一句给你 API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins(),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


# ---------------- 数据库 ----------------
@contextmanager
def db():
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                code       TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS moods(
                user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                day        TEXT NOT NULL,
                tone       TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, day)
            );
            """
        )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


init_db()


# ---------------- 极简限流 ----------------
# 单进程内存版，够挡住随手枚举；多实例部署请换成网关层限流。
_hits: dict[str, list[float]] = defaultdict(list)


def rate_limit(key: str, limit: int = 60, window: int = 60) -> None:
    now = time.time()
    arr = [t for t in _hits[key] if now - t < window]
    if len(arr) >= limit:
        raise HTTPException(status_code=429, detail="too many requests")
    arr.append(now)
    _hits[key] = arr


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------- 接口 ----------------
@app.get("/health")
def health():
    return {"ok": True}


@app.post("/api/code", status_code=201)
def create_code(request: Request):
    """新建一个同步码。码本身就是凭证，请像密码一样保管。"""
    rate_limit("code:" + client_ip(request), limit=20, window=60)
    code = "-".join(
        "".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(2)
    )
    with db() as c:
        c.execute("INSERT INTO users(code, created_at) VALUES(?, ?)", (code, now_iso()))
    return {"code": code}


def user_id_of(c: sqlite3.Connection, code: str) -> int:
    row = c.execute("SELECT id FROM users WHERE code = ?", (code,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="code not found")
    return row["id"]


@app.get("/api/moods/{code}")
def get_moods(code: str, request: Request):
    """拉取这个码下的全部记录，带更新时间，方便前端按日期合并。"""
    rate_limit("read:" + client_ip(request), limit=120, window=60)
    with db() as c:
        uid = user_id_of(c, code)
        rows = c.execute(
            "SELECT day, tone, updated_at FROM moods WHERE user_id = ? ORDER BY day",
            (uid,),
        ).fetchall()
    return {
        "days": {
            r["day"]: {"tone": r["tone"], "at": r["updated_at"]} for r in rows
        }
    }


class MoodIn(BaseModel):
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    tone: Literal["tired", "wronged", "praise"]


@app.put("/api/moods/{code}")
def put_mood(code: str, body: MoodIn, request: Request):
    """写某一天的心情。同一天重复写会覆盖。"""
    rate_limit("write:" + client_ip(request), limit=120, window=60)
    ts = now_iso()
    with db() as c:
        uid = user_id_of(c, code)
        c.execute(
            """
            INSERT INTO moods(user_id, day, tone, updated_at)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(user_id, day) DO UPDATE SET
                tone = excluded.tone,
                updated_at = excluded.updated_at
            """,
            (uid, body.day, body.tone, ts),
        )
    return {"ok": True, "at": ts}


@app.delete("/api/moods/{code}")
def clear_moods(code: str, request: Request):
    """清空这个码下的所有记录，方便用户随时反悔。"""
    rate_limit("clear:" + client_ip(request), limit=10, window=60)
    with db() as c:
        uid = user_id_of(c, code)
        c.execute("DELETE FROM moods WHERE user_id = ?", (uid,))
    return {"ok": True}
