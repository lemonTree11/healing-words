"""生成 README 用的截图，存到 docs/screenshots/。

跑法（在项目根目录）：
    .\\server\\.venv\\Scripts\\python.exe scripts/screenshots.py

依赖 playwright（已在 server/.venv 里），用本机 Chrome，不下载额外浏览器。
"""

from __future__ import annotations

import base64
import functools
import http.server
import socket
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "screenshots"
MOOD_SEED = """
() => {
  const d = {};
  const now = new Date();
  for (let i = 0; i < 19; i++) {
    if (i % 5 === 3) continue;
    const x = new Date(now);
    x.setDate(now.getDate() - i);
    const k = x.getFullYear() + '-' +
      String(x.getMonth() + 1).padStart(2, '0') + '-' +
      String(x.getDate()).padStart(2, '0');
    d[k] = { tone: ['tired', 'wronged', 'praise'][i % 3], at: x.toISOString() };
  }
  localStorage.setItem('healing_mood_v1', JSON.stringify(d));
}
"""


def _serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    httpd = http.server.ThreadingHTTPServer(
        ("127.0.0.1", port), functools.partial(Quiet, directory=str(ROOT))
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{port}/healing-warm.html"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    httpd, url = _serve()
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="chrome", headless=True)
            except Exception:
                browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(
                viewport={"width": 430, "height": 932}, device_scale_factor=2
            )
            page = ctx.new_page()
            page.goto(url, wait_until="load")
            page.wait_for_timeout(2500)                 # 等手写字体到位

            page.screenshot(path=str(OUT / "01-home.png"))
            print("01-home.png")

            page.click('.choice[data-tone="wronged"]')
            page.wait_for_function(
                "() => document.getElementById('quote').textContent.trim().length > 5"
            )
            page.wait_for_timeout(2200)                 # 逐字动画走完
            page.screenshot(path=str(OUT / "02-answer.png"))
            print("02-answer.png")

            page.click("#save")
            page.wait_for_function(
                "() => { const i = document.getElementById('shot');"
                " return i && i.complete && i.naturalWidth === 900; }",
                timeout=25000,
            )
            info = page.evaluate(
                """async () => {
                    const img = document.getElementById('shot');
                    const blob = await (await fetch(img.src)).blob();
                    return { size: blob.size, type: blob.type, natW: img.naturalWidth };
                }"""
            )
            print("  存图:", info)
            assert info["type"] == "image/png" and info["size"] > 10000, "存图没拿到 PNG"

            data_url = page.evaluate(
                """async () => {
                    const img = document.getElementById('shot');
                    const blob = await (await fetch(img.src)).blob();
                    return await new Promise(resolve => {
                        const reader = new FileReader();
                        reader.onload = () => resolve(reader.result);
                        reader.onerror = () => resolve('READ_ERROR');
                        reader.readAsDataURL(blob);
                    });
                }"""
            )
            if not str(data_url).startswith("data:image/png;base64,"):
                print("  DEBUG:", repr(str(data_url))[:150])
            assert str(data_url).startswith("data:image/png;base64,"), "data URL 不对"
            (OUT / "03-card.png").write_bytes(
                base64.b64decode(str(data_url).split(",", 1)[1])
            )
            print("03-card.png")
            page.click("#closesheet")

            page.evaluate(MOOD_SEED)
            page.reload(wait_until="load")
            page.wait_for_timeout(1200)
            page.click("#openmood")
            page.wait_for_selector("#mood:not(.hide)")
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "04-mood.png"))
            print("04-mood.png")

            ctx.close()
            browser.close()
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    main()