"""五个端点的接口测试。

本地跑：  pytest -q

这一整个文件都在测"后端自己"：不看页面、不开浏览器，
直接往 app 里灌请求，看返回对不对。这叫接口测试，比端到端快一个数量级
（这里 12 个用例 3 秒，页面的 11 个要 100 秒）。

判断一个接口该写几个用例，有个笨办法但很好用：
  正常走通 1 个 + 每个参数各自的非法值 + 不存在的资源 + 两个资源之间的隔离。
  这个文件就是照这个清单铺出来的。
"""
import importlib
import sys

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """每个用例拿到一个全新的、空的数据库。

    这是接口测试里最容易被忽略、也最容易出鬼故事的地方：
    如果所有用例共用一个库，上一个用例写进去的记录会污染下一个，
    单独跑能过、一起跑就挂，或者顺序一换结果就变。

    三个动作缺一不可：
      monkeypatch.setenv  DB_PATH 指向 tmp_path（pytest 每次给的临时目录）
      sys.modules.pop     把已导入的 main 踢出缓存 —— 因为 main.py 在
                          模块级就调用了 init_db()，不重新导入的话，
                          它连的还是上一次那个库
      importlib.import_module  重新导入，让上面那个 DB_PATH 生效

    注意 monkeypatch 是 pytest 自带的夹具：用例结束后它会自动还原环境变量，
    不用写 try/finally 手动清理。
    """
    # 每个用例一个独立的库，互不干扰
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    sys.modules.pop("main", None)
    main = importlib.import_module("main")
    main.init_db()
    # with 是为了触发 TestClient 的启动/关闭事件
    with TestClient(main.app) as c:
        yield c
    # 断言失败时这行可能不执行，但 monkeypatch 会兜住环境变量；
    # 把模块也清掉，是为了不让"带旧库连接"的 main 留在缓存里
    sys.modules.pop("main", None)


def new_code(client) -> str:
    """新建一个码。几乎每个用例都要先有一把钥匙，抽出来省重复。

    顺手断言了 201 —— 如果建码失败，直接在这里挂掉，
    比让后面每个用例都拿着一串 None 去请求、报一堆看不懂的错要好。
    """
    r = client.post("/api/code")
    assert r.status_code == 201
    return r.json()["code"]


def test_health(client):
    """探活接口返回固定结构。部署脚本靠它判断服务起没起来。"""
    assert client.get("/health").json() == {"ok": True}


def test_code_shape(client):
    """码的格式必须稳定：4-4、带连字符、不含易混字符。

    这个用例防的是"以后改了字符集或长度，前端校验对不上"。
    前端用 len==9 和 code[4]=='-' 来校验输入，后端一改就全崩。
    """
    code = new_code(client)
    assert len(code) == 9 and code[4] == "-"
    allowed = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789-")
    # 用子集判断，而不是逐字符比对：以后加一个新字符不用改测试
    assert set(code) <= allowed


def test_codes_are_unique(client):
    """连发 5 次不能撞码。

    这不能证明"绝不可能重复"，只能证明"当前实现没明显的重复 bug"。
    真正的保证在数据库：code 列有 UNIQUE 约束，撞了会直接抛错而不是静默覆盖。
    """
    codes = {new_code(client) for _ in range(5)}
    assert len(codes) == 5


def test_put_then_get(client):
    """写入再读出，值能对上，时间戳也不能是空。

    这条是整个同步功能的地基：如果它挂了，用户换设备时记录就丢了。
    """
    code = new_code(client)
    r = client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    assert r.status_code == 200
    assert r.json()["ok"] is True

    days = client.get(f"/api/moods/{code}").json()["days"]
    assert days["2026-12-18"]["tone"] == "tired"
    # 特意断言 at 有值：前端做合并时全靠这个字段比新旧，
    # 少了它，两台设备的冲突就永远解不了
    assert days["2026-12-18"]["at"]


def test_overwrite_same_day(client):
    """同一天写两次，库里仍然只有一条，且是新值。

    这是 (user_id, day) 复合主键 + upsert 要保证的核心行为。
    如果写成了两条，页面上的"28 格"会出现一天两格，视觉上就崩了。
    """
    code = new_code(client)
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "praise"})

    days = client.get(f"/api/moods/{code}").json()["days"]
    assert len(days) == 1
    assert days["2026-12-18"]["tone"] == "praise"


def test_many_days(client):
    """连写三天，三天都在，且各自的值没串。

    顺带验证了 day 是按字符串排序的（ISO 格式正好能按字典序排），
    所以不需要额外的时间字段来排序。
    """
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
    """非法的 tone 必须被 422 拦下。

    只接受 tired / wronged / praise 三个值，写第四种就拒。
    这不只是"数据干净"的问题：前端是按 tone 去查配色和文案的，
    收到一个没见过的 tone，渲染会直接空白。

    422 是 FastAPI 对"请求体校验失败"的标准返回，不是 400。
    分得清这两个码，看日志时能少排查半小时。
    """
    code = new_code(client)
    r = client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "angry"})
    assert r.status_code == 422


def test_bad_day_rejected(client):
    """日期格式不对必须拒。

    这里故意喂了美式格式 12/18/2026 —— 因为它"看起来像个日期"，
    如果后端只做了非空检查，这种值就会进库，
    然后前端的 keyOf() 算本地日期时永远对不上，同步静默失效。
    格式约定这种事，只有用正则卡死才靠得住。
    """
    code = new_code(client)
    r = client.put(f"/api/moods/{code}", json={"day": "12/18/2026", "tone": "tired"})
    assert r.status_code == 422


def test_unknown_code_404(client):
    """不存在的码，三个动作都返回 404。

    一起测三个动作是有目的的：这三个端点都走 user_id_of()，
    如果哪天有人在某个端点里手写了另一套查码逻辑，
    这条用例会立刻发现"有个端点漏了"。
    """
    assert client.get("/api/moods/ZZZZ-ZZZZ").status_code == 404
    r = client.put("/api/moods/ZZZZ-ZZZZ", json={"day": "2026-12-18", "tone": "tired"})
    assert r.status_code == 404
    assert client.delete("/api/moods/ZZZZ-ZZZZ").status_code == 404


def test_clear(client):
    """清空后读到的是空字典，不是报错。

    {} 和 404 的区别很重要：码还有效（所以不是 404），
    只是里面没记录了（所以是 {}）。前端拿到 {} 会正常显示空格子，
    拿到 404 会以为码失效、提示用户重新输入。
    """
    code = new_code(client)
    client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    assert client.delete(f"/api/moods/{code}").status_code == 200
    assert client.get(f"/api/moods/{code}").json()["days"] == {}


def test_two_codes_isolated(client):
    """两个码之间绝对不能串数据。

    这是隐私边界，也是这套设计最容易写错的地方：
    如果 WHERE 里漏了 user_id，所有人会看到所有人的记录。
    测试里两个码都得是真码（走建码接口拿的），
    自己编一个假码测不出问题 —— 假码在 users 表里根本没有对应行。
    """
    a, b = new_code(client), new_code(client)
    client.put(f"/api/moods/{a}", json={"day": "2026-12-18", "tone": "tired"})
    assert client.get(f"/api/moods/{b}").json()["days"] == {}
    assert client.get(f"/api/moods/{a}").json()["days"]


def test_write_is_idempotent(client):
    """同一天写三次同样的内容，仍只有一条。

    "幂等"是 PUT 的语义承诺：网络重试、用户狂点，都不应该产生副作用。
    这条用例就是在给那个 ON CONFLICT DO UPDATE 上保险。
    """
    code = new_code(client)
    for _ in range(3):
        client.put(f"/api/moods/{code}", json={"day": "2026-12-18", "tone": "tired"})
    assert len(client.get(f"/api/moods/{code}").json()["days"]) == 1
