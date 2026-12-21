"""端到端测试的公共夹具。

每次跑测试都会现起一个后端（独立临时数据库）+ 一个静态文件服务器，
不碰你本地正在跑的服务和真实数据。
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

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
VENV_PY = SERVER_DIR / ".venv" / "Scripts" / "python.exe"
if not VENV_PY.exists():                     # macOS / Linux 上的路径
    VENV_PY = SERVER_DIR / ".venv" / "bin" / "python"
PAGE = ROOT / "healing-warm.html"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status < 500:
                    return
        except Exception as exc:             # 服务还没起来
            last = exc
            time.sleep(0.25)
    raise RuntimeError(f"等不到 {url}：{last}")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    """静态服务器，别把每条请求都刷进 pytest 输出。"""

    def log_message(self, *args):            # noqa: D102
        pass


@pytest.fixture(scope="session")
def api_url(tmp_path_factory) -> str:
    """独立数据库起一个真后端。"""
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
    """静态服务器，指向项目根目录。"""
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
    with sync_playwright() as pw:
        try:
            br = pw.chromium.launch(channel="chrome", headless=True)
        except Exception:                    # 没装 Chrome 的机器退回自带 chromium
            br = pw.chromium.launch(headless=True)
        yield br
        br.close()


@pytest.fixture
def make_page(browser, page_base, api_url):
    """造一个干净的浏览器上下文（等于一台新设备），返回打开页面的函数。"""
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