"""端到端测试的公共夹具。

每次跑测试都会现起一个后端（独立临时数据库）+ 一个静态文件服务器，
不碰你本地正在跑的服务和真实数据。

为什么端到端（E2E）要这么麻烦？
因为它测的是"整条链路真的通不通"：浏览器渲染 → 点按钮 → fetch → FastAPI
→ SQLite → 返回 → 页面更新。接口测试（test_api.py）验证的是每一段各自对，
但"手机上的点一下，记录真的存进去了"这件事，只有 E2E 能证明。

这个文件里最值得学的三件事：
  1. 端口不能写死 —— 8000/8010 都可能被你本地别的服务占着，
     所以用 _free_port() 让系统随便给一个。
  2. 服务不能靠 sleep 等 —— 用 _wait_http() 轮询 /health，
     起来了就立刻走，比固定睡 3 秒既快又稳。
  3. session 级 / function 级夹具的分工 —— 起浏览器很贵（几秒），
     所以整个会话只起一次；而每个用例必须是一个干净的"新手机"。
"""

from __future__ import annotations

import functools
import http.server
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
import urllib.error
import urllib.request

import pytest
from playwright.sync_api import sync_playwright

# parents[2]：从 tests/e2e/conftest.py 往上三层，就是项目根目录。
# 用 __file__ 推路径而不是写死字符串，这样仓库 clone 到任何位置都能跑。
ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
VENV_PY = SERVER_DIR / ".venv" / "Scripts" / "python.exe"
if not VENV_PY.exists():                     # macOS / Linux 上的路径
    VENV_PY = SERVER_DIR / ".venv" / "bin" / "python"
PAGE = ROOT / "healing-warm.html"


def _free_port() -> int:
    """向系统要一个当前空闲的端口。

    套路是：bind 到端口 0，系统会随机分配一个空闲端口，
    然后从 socket 上读出它实际绑了哪个。读完 socket 就关，
    端口理论上可能被别的进程抢走，但在测试这种短时间窗里基本不会。

    比写死 8010 强的地方：你本地开着后端调试时，测试照样能跑。
    """
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout: float = 25.0) -> None:
    """轮询等到这个地址能访问，最多等 timeout 秒。

    这是 E2E 里最关键的"等待策略"：uvicorn 从进程启动到能响应请求
    要几百毫秒到几秒（取决于机器和冷启动）。如果直接 sleep(3)，
    慢机器上会挂、快机器上白等。轮询才是两头都不吃亏的写法。

    判断条件是 status < 500 —— 不是 == 200。
    因为这里只关心"服务活着"，4xx 也算活着。
    真正校验业务正确性是后面各用例的事。
    """
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status < 500:
                    return
        except Exception as exc:             # 服务还没起来
            last = exc
            time.sleep(0.25)                 # 250ms 一次，够密也不烧 CPU
    raise RuntimeError(f"等不到 {url}：{last}")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """静态服务器，别把每条请求都刷进 pytest 输出。

    SimpleHTTPRequestHandler 默认会把每个 GET 打到 stderr，
    一次 E2E 跑下来几百行噪音，真正失败的报错被淹在里面。
    重写 log_message 成空函数就够了。
    """

    def log_message(self, *args):            # noqa: D102
        pass


@pytest.fixture(scope="session")
def api_url(tmp_path_factory) -> str:
    """独立数据库起一个真后端。

    真后端 vs TestClient：TestClient 是在同一个进程里"假装发请求"，
    而这里是真的拉起 uvicorn 进程、走真 TCP。区别在于
    CORS 这类和浏览器/网络层相关的行为，只有真进程 + 真浏览器才测得出来。
    （TestClient 里 CORS 根本不生效，因为压根没有跨域这回事。）

    scope="session"：整个测试会话只起一个。起服务要 1-2 秒，
    11 个用例各起一次就是 20 秒白花。

    DB_PATH 指到 tmp_path_factory 给的临时目录 —— 这是隔离的核心。
    绝对不能让它落到 server/ 下的默认库上，否则跑一次测试
    就污染了你自己的真实记录。

    stdout/stderr 指向 DEVNULL：uvicorn 的启动日志和请求日志对本测试没价值，
    真出错时是 pytest 的异常栈说明问题，不是 uvicorn 的日志。

    try/finally 里的 terminate → wait(10) → kill 是标准三段式：
    先礼后兵。SIGTERM 给它机会自己退，10 秒还不走就强杀。
    少了 kill，Windows 上偶尔会留下僵尸 python 进程占着端口。
    """
    port = _free_port()
    env = dict(os.environ)
    env["DB_PATH"] = str(tmp_path_factory.mktemp("db") / "test.db")
    proc = subprocess.Popen(
        [str(VENV_PY), "-m", "uvicorn", "main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(SERVER_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        _wait_http(base + "/health")
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="session")
def page_base() -> str:
    """静态服务器，指向项目根目录。

    为什么不直接用 file:// 打开 HTML？
    因为 file:// 协议下浏览器的安全策略和 http:// 不一样，
    fetch、localStorage、canvas 导出的行为都可能不同 ——
    用 file:// 测出来的"通过"不能代表真实环境。

    functools.partial 是在给 handler 预先绑上 directory 参数，
    因为 ThreadingHTTPServer 只会传 (request, client_address, server) 三个参数，
    不允许多塞一个目录进去。

    daemon=True：这个线程随着主进程一起死，不会拖住 pytest 退出。
    """
    port = _free_port()
    handler = functools.partial(_QuietHandler, directory=str(ROOT))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()


@pytest.fixture(scope="session")
def browser():
    """一个浏览器实例，整个会话共用。

    优先 channel="chrome"（用系统已装的 Chrome），因为：
      · 不用额外下载 100+MB 的 chromium
      · 测的就是用户真正会用的那个浏览器
    except 分支兜底：换到没装 Chrome 的机器时，退回 playwright 自带的 chromium，
    测试照样能跑，不用改代码。

    headless=True：不弹窗口。本地调试想看画面时，
    可以手动改成 False，肉眼看得更清楚。
    """
    with sync_playwright() as pw:
        try:
            br = pw.chromium.launch(channel="chrome", headless=True)
        except Exception:                    # 没装 Chrome 的机器退回自带 chromium
            br = pw.chromium.launch(headless=True)
        yield br
        br.close()


@pytest.fixture
def make_page(browser, page_base, api_url):
    """造一个干净的浏览器上下文（等于一台新设备），返回打开页面的函数。

    这里有个刻意设计：scope 是 function（默认），不是 session。
    因为每调一次 new_context() 都是一个全新的、空的 localStorage ——
    正好等于"用户换了一台新手机"。同步码功能要测的就是这个场景：
    在 A 设备存了记录，拿码去 B 设备能不能拉回来。
    如果所有用例共用一个 context，localStorage 会串，
    测"新设备"的那条用例永远是假的通过。

    viewport 430×900：大约 iPhone 14 Pro Max 的尺寸。
    这个页面是为手机竖屏设计的，桌面尺寸下看不出真实的排版问题。

    URL 上带 ?api= 是故意的：页面靠这个参数决定后端地址，
    所以测试可以指向随机端口的临时后端，而线上部署时不用改一行代码。

    wait_for_function 等 API_BASE 就绪：
    页面是同步脚本，理论上 load 事件后就该好了，
    但 wait_until="load" 完成时内联脚本的执行时机不保证。
    多等这一下，能避免一类"偶尔第一条断言就失败"的随机挂。

    yield 之后统一 close 所有 context：
    不关的话，几十个 context 堆在一个浏览器里，内存会涨到影响后面的用例。
    """
    contexts = []

    def _open():
        ctx = browser.new_context(viewport={"width": 430, "height": 900})
        contexts.append(ctx)
        page = ctx.new_page()
        page.goto(f"{page_base}/healing-warm.html?api={api_url}", wait_until="load")
        page.wait_for_function("() => typeof API_BASE !== 'undefined' && API_BASE !== ''")
        return page

    yield _open
    for c in contexts:
        c.close()