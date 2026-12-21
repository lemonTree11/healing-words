"""留一句给你 · 心情记录后端

只有五个端点：健康检查、新建同步码、读、写、清空。
只存「哪天 + 哪种情绪」，不存任何文字。

设计上的几个决定，先说清楚：

1) 为什么用 sqlite3 标准库，不用 ORM（SQLAlchemy）？
   这张表一共两个、字段加起来不到十个，用 ORM 是给自己加一层要学的东西。
   标准库的 sqlite3 自带在 Python 里，装都不用装，整个后端只依赖 fastapi 和 uvicorn。

2) 为什么不用 PostgreSQL？
   这是个"一个人维护"的量级，每天可能就几十次读写。
   SQLite 单文件、备份就是拷贝一个文件，运维成本接近零。
   等到并发真的扛不住了再换，那时候才有必要。

3) 为什么没有用户表以外的任何表？
   不记录 IP、不记录设备、不记录访问日志。
   少存一样东西，就少一份要保护、要解释、要删掉的责任。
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
# 剩下的 32 个字符，8 位 = 32^8 ≈ 1.1 万亿种，撞码和暴力枚举都不现实
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def db_path() -> str:
    """数据库位置。

    用环境变量而不是写死路径，是为了让测试能把库指到临时目录
    —— 不然跑一次测试就把你本地的真实数据写了。
    """
    return os.getenv("DB_PATH", "heal.db")


def allow_origins() -> list[str]:
    """允许跨域的来源，逗号分隔。

    开发时默认 * （什么都放行），上线时必须改成页面的具体域名。
    留 * 的风险是：任何网站都能拿用户的浏览器去调你的接口。
    虽然这个后端没什么可偷的，但习惯要立住。
    """
    raw = os.getenv("ALLOW_ORIGINS", "*")
    return [o.strip() for o in raw.split(",") if o.strip()]


app = FastAPI(title="留一句给你 API", version="1.0")

# CORS 必须配的原因：页面在 A 域名（比如 doubao.link），接口在 B 域名（api.xxx）。
# 浏览器的同源策略默认禁止这种跨域请求，表现是控制台报 CORS 错误、请求根本没到服务器。
#
# allow_methods 里必须显式列出 PUT —— 前端写记录用的是 PUT，
# 少写一个方法，表现就是"生成码能成功、但记录同步不过去"，很难一眼看出原因。
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins(),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


# ---------------- 数据库 ----------------
@contextmanager
def db():
    """一次连接 = 一次事务。

    @contextmanager 让这个函数能用 with db() as c: 的写法，
    关键在于 finally 里一定要 close，而不是靠 GC ——
    SQLite 的连接不关，长时间运行会把文件锁住，后面写入全部超时。

    commit 放在 yield 之后、close 之前：这样只有正常走完的代码才提交，
    中途抛异常的自动回滚（不 commit 就等于回滚）。

    row_factory = sqlite3.Row：查询结果可以用 r["day"] 按列名取值，
    不用记 r[0] 是第几列。表结构一改，按下标取的地方全会错位。
    """
    conn = sqlite3.connect(db_path())
    conn.row_factory = sqlite3.Row
    # WAL 模式：读写可以并发（普通模式读会挡住写）。
    # 对我们这种"偶尔写、经常读"的场景，明显更顺。
    conn.execute("PRAGMA journal_mode=WAL")
    # 外键约束在 SQLite 里默认是关的，必须每次连接手动打开，
    # 否则 ON DELETE CASCADE 不生效，删用户会留下一堆孤儿记录。
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """建表。用 IF NOT EXISTS，所以每次启动调用都安全。

    users 和 moods 拆两张表，不是过度设计：
    同步码属于"人"，某天的心情属于"记录"，一个码对应多条记录。
    如果把码直接存在 moods 里，每行都重复一遍码，改码时要更新几十行。

    moods 的主键是 (user_id, day) —— 这是关键设计：
    同一个人同一天只能有一条记录，重复写会覆盖（见 put_mood 的 upsert）。
    这样"一天换三次情绪"不会堆出三行，页面上的格子也不会重复。
    """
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
    """统一的时间格式：UTC 的 ISO 8601，精确到秒。

    为什么要统一到 UTC 而不是本地时间？
    服务器可能在任何时区，用户也在任何时区。存 UTC，比较和排序都不会错。
    前端显示的时候再按本地时区换算。

    不存毫秒（timespec="seconds"）：这个场景一秒内的两次写入，
    谁先谁后对用户没意义，少几位还能让 JSON 短一点。
    """
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# 模块导入时就建表。
# 这里不做成 startup 事件，是因为测试里会重新导入这个模块，
# 导入即建表能让测试拿到的环境一定是完整的。
init_db()


# ---------------- 极简限流 ----------------
# 实现说明（这是最"教学版"的限流写法）：
#
# 每个 key 记一个时间戳列表，每次请求先把窗口外的旧记录过滤掉，
# 再看剩下的有多少个：
#   没到上限 → 记一笔，放行
#   到了上限 → 抛 429
#
# 这就是最朴素的滑动窗口限流，好处是零依赖、看得懂。
#
# 它的局限必须说清楚，不然上线会以为万事大吉：
#   · 存在进程内存里，重启就清空
#   · 多进程（uvicorn --workers 4）时每个进程各算各的，实际限额是 4 倍
#   · 多实例部署时完全失效 —— 那时要挪到 Nginx/Caddy 或 Redis 层
#   · 用 IP 做 key，同一出口 NAT 后面的一群人会被算成一个人
#
# 对付"随手枚举同步码"够用：8 位码有上万亿种，20 次/分钟根本试不出来。
_hits: dict[str, list[float]] = defaultdict(list)


def rate_limit(key: str, limit: int = 60, window: int = 60) -> None:
    now = time.time()
    # 列表推导重建一遍，等于顺手做了清理，不会无限增长
    arr = [t for t in _hits[key] if now - t < window]
    if len(arr) >= limit:
        # 429 Too Many Requests，是"太频繁"的标准状态码
        raise HTTPException(status_code=429, detail="too many requests")
    arr.append(now)
    _hits[key] = arr


def client_ip(request: Request) -> str:
    """取真实客户端 IP。

    部署在 Caddy/Nginx 后面时，request.client.host 拿到的是反代的内网 IP，
    所有人都会变成同一个 127.0.0.1，限流就没意义了。
    真实 IP 在 X-Forwarded-For 头里，格式是"客户端, 代理1, 代理2"，
    取第一个才是用户。

    注意：这个头是客户端可以伪造的，所以只在"你确信前面一定有反代"时才可信。
    """
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ---------------- 接口 ----------------
@app.get("/health")
def health():
    """健康检查。给部署脚本和监控用的，不返回任何业务数据。

    有了它，docker-compose 的 healthcheck、Caddy 的上游探活都能判断
    服务是不是真的起来了 —— 而不是"端口通了就算好"。
    """
    return {"ok": True}


@app.post("/api/code", status_code=201)
def create_code(request: Request):
    """新建一个同步码。码本身就是凭证，请像密码一样保管。

    201 Created 而不是 200：这个请求确实新建了一个资源，
    状态码说对，前端和监控才能正确分类。

    secrets.choice 而不是 random.choice：
    random 是伪随机，知道种子就能预测；secrets 用的是操作系统的真随机源，
    专门用于生成凭证。这是安全代码里不能省的一个字。

    两个四位的拼接（"ABCD-EFGH"）是为了好抄：
    一次念四位不容易错，也不容易在中间漏掉一位。
    """
    rate_limit("code:" + client_ip(request), limit=20, window=60)
    code = "-".join(
        "".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(2)
    )
    with db() as c:
        c.execute("INSERT INTO users(code, created_at) VALUES(?, ?)", (code, now_iso()))
    return {"code": code}


def user_id_of(c: sqlite3.Connection, code: str) -> int:
    """码 → 内部 user_id。

    所有按码操作的接口都先过这一层，好处是：
      · 码不存在时统一返回 404，不用每个接口各写一遍
      · 后面所有 SQL 都用整数 id 关联，不用拿字符串码去 join

    参数化查询（那个 ?）必须用，绝不能字符串拼接 SQL ——
    拼接就是 SQL 注入的入口，哪怕这里的数据看起来"只有字母数字"。
    """
    row = c.execute("SELECT id FROM users WHERE code = ?", (code,)).fetchone()
    if not row:
        # 404 而不是 403：不告诉对方"这个码存在但你没权限"，
        # 免得被用来探测哪些码是有效的
        raise HTTPException(status_code=404, detail="code not found")
    return row["id"]


@app.get("/api/moods/{code}")
def get_moods(code: str, request: Request):
    """拉取这个码下的全部记录，带更新时间，方便前端按日期合并。

    返回结构特意做成 {日期: {...}} 的字典，而不是数组：
    前端合并时要按日期查，字典直接 remote[k] 就行，数组还得先建索引。

    带 updated_at 是必须的 —— 没有它，两台设备都改过同一天时，
    前端无法判断该用哪个值。
    """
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
    """写入时的请求体校验。

    这两行就是整个"输入校验"，但比手写 if 强得多：
      · pattern 保证 day 一定是 YYYY-MM-DD，写乱格式直接被 FastAPI 拒掉（422）
      · Literal 保证 tone 只能是三个值之一

    为什么非要校验？因为前端是可以被绕过的。
    有人在控制台里直接 fetch 一个 tone="<script>" 进来，如果不校验，
    脏数据就进了库，以后渲染时可能就是一次 XSS。
    所有来自客户端的数据都必须当成不可信的。
    """

    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    tone: Literal["tired", "wronged", "praise"]


@app.put("/api/moods/{code}")
def put_mood(code: str, body: MoodIn, request: Request):
    """写某一天的心情。同一天重复写会覆盖。

    为什么用 PUT 而不是 POST？
    PUT 的语义是"把这个资源放到这个位置"，同一个请求发十次，结果一样（幂等）。
    这里 day 就是位置，正好合适。POST 则会让人以为是"新增一条"。

    ON CONFLICT ... DO UPDATE 是 SQLite 的 upsert 写法（3.24+ 支持）。
    配合主键 (user_id, day)，效果是"有就改，没有就插"，一条 SQL 搞定。
    换成先 SELECT 再判断 IF，就变成了两次往返 + 一个竞态窗口。
    """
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
    # 把服务器时间回给前端：前端的本地时钟可能是错的，
    # 合并时以服务器这个时间为准更可靠
    return {"ok": True, "at": ts}


@app.delete("/api/moods/{code}")
def clear_moods(code: str, request: Request):
    """清空这个码下的所有记录，方便用户随时反悔。

    只删 moods，不删 users —— 码还能继续用，只是记录空了。
    这是有意的：用户点"清空"是想抹掉情绪记录，不是想注销这个码。

    真要连码一起删，再加一个端点，别偷偷在这里做。
    """
    rate_limit("clear:" + client_ip(request), limit=10, window=60)
    with db() as c:
        uid = user_id_of(c, code)
        c.execute("DELETE FROM moods WHERE user_id = ?", (uid,))
    return {"ok": True}
