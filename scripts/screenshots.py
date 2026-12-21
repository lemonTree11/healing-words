"""生成 README 用的截图，存到 docs/screenshots/。

跑法（在项目根目录）：
    .\\server\\.venv\\Scripts\\python.exe scripts/screenshots.py

依赖 playwright（已在 server/.venv 里），用本机 Chrome，不下载额外浏览器。

这个小脚本解决的是一个很实际的问题：README 里的图会过期。
改了样式以后没人会记得手动重新截四张图，所以把它做成一条命令。

几处不显然但必要的处理：
  · device_scale_factor=2 —— 手机屏是 2 倍像素密度。按 1 倍截出来的图
    在高分屏上看发虚，插到 README 里显得很业余。
  · 每张图前面都有 wait_for_timeout —— 字号字体、逐字动画、canvas 画图
    都是异步的，截早了就是一张半成品。
  · 存图那张不走 page.screenshot，而是把 canvas 的结果读出来落盘
    （原因见下方注释，这里踩过一次坑）。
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

# 往 localStorage 里灌一段"最近三周来过很多次"的假记录，
# 这样心情页的截图不会是空白的 28 格。
#
# 几个细节：
#   i % 5 === 3 时刻意跳过 —— 让格子里有几个空位，看起来才真实，
#   全满反而假。
#   日期用本地时间自己拼（getFullYear/getMonth/getDate），
#   不能用 toISOString().slice(0,10) —— 那是 UTC，晚上 8 点后会差一天，
#   灌进去的 key 和页面算出来的 key 对不上，格子全空。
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
    """起一个临时静态服务器，返回 (服务对象, 页面地址)。

    为什么不用 file:// 直接打开？canvas 在 file:// 下有些行为不一致
    （尤其涉及字体和图片跨源时会被判为"污染画布"，导致导出失败）。
    起个 http 服务最省心，代价只有几十行。

    端口用 0 让系统分配，避免和本机 8000/8010 上跑着的东西撞车。
    """

    class Quiet(http.server.SimpleHTTPRequestHandler):
        # 默认会把每个 GET 打到 stderr，这里静音，输出只留截图进度
        def log_message(self, *args):
            pass

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    httpd = http.server.ThreadingHTTPServer(
        ("127.0.0.1", port), functools.partial(Quiet, directory=str(ROOT))
    )
    # daemon=True：脚本结束时线程自动收掉，不会让进程挂着不退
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
                # 换到没装 Chrome 的机器时退回自带 chromium，脚本不用改
                browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(
                viewport={"width": 430, "height": 932}, device_scale_factor=2
            )
            page = ctx.new_page()
            page.goto(url, wait_until="load")
            # 手写体 Ma Shan Zheng 是从 CDN 拉的，几 MB 的中文字库，
            # 不等它就截图，字会先以衬线体显示、然后跳变 —— 图就花了
            page.wait_for_timeout(2500)                 # 等手写字体到位

            page.screenshot(path=str(OUT / "01-home.png"))
            print("01-home.png")

            page.click('.choice[data-tone="wronged"]')
            # 先等文字开始出现，再等动画时长。两个等待的作用不同：
            # 前一个确认"话术真的来了"，后一个保证"字全部浮完了"
            page.wait_for_function(
                "() => document.getElementById('quote').textContent.trim().length > 5"
            )
            page.wait_for_timeout(2200)                 # 逐字动画走完
            page.screenshot(path=str(OUT / "02-answer.png"))
            print("02-answer.png")

            page.click("#save")
            # 等 naturalWidth === 900 而不是 > 0：
            # 占位图是 1×1，> 0 会立刻成立，那就截到一张空白的存图面板
            page.wait_for_function(
                "() => { const i = document.getElementById('shot');"
                " return i && i.complete && i.naturalWidth === 900; }",
                timeout=25000,
            )
            # 先做一次体检：看看这张图到底是不是真的 PNG、有多大。
            # 这一步是因为踩过坑 —— 之前拿到过 42 字节的空图，
            # 页面看着"有图"，其实是空白。断言 size > 10000 就是防这个。
            info = page.evaluate(
                """async () => {
                    const img = document.getElementById('shot');
                    const blob = await (await fetch(img.src)).blob();
                    return { size: blob.size, type: blob.type, natW: img.naturalWidth };
                }"""
            )
            print("  存图:", info)
            assert info["type"] == "image/png" and info["size"] > 10000, "存图没拿到 PNG"

            # 为什么不用 page.screenshot 截这个卡片？
            # 因为那张图是 canvas 生成的 900×1200，屏幕上只显示缩略版。
            # 截图拿到的是"带页面背景的一小块"，而不是原图。
            # 所以走：fetch(blob) → FileReader → dataURL → base64 解码 → 写文件。
            #
            # 为什么绕 FileReader 而不直接用 canvas.toDataURL()？
            # 因为 img.src 已经是 blob: URL 了，拿不到原来的 canvas 引用。
            # FileReader 能把任何 blob 转成 dataURL，是这里唯一干净的路。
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
            # 出错时打印前 150 字符，比只报"断言失败"好查得多
            if not str(data_url).startswith("data:image/png;base64,"):
                print("  DEBUG:", repr(str(data_url))[:150])
            assert str(data_url).startswith("data:image/png;base64,"), "data URL 不对"
            # split(",", 1)[1] 取逗号后面的纯 base64，前面的头不能进解码
            (OUT / "03-card.png").write_bytes(
                base64.b64decode(str(data_url).split(",", 1)[1])
            )
            print("03-card.png")
            page.click("#closesheet")

            # 心情页需要历史数据才好看：灌假数据 → 刷新让页面重新读 → 打开面板
            page.evaluate(MOOD_SEED)
            page.reload(wait_until="load")
            page.wait_for_timeout(1200)
            page.click("#openmood")
            page.wait_for_selector("#mood:not(.hide)")
            # 面板是带过渡动画弹出的，等它停稳再截，否则会截到半透明状态
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / "04-mood.png"))
            print("04-mood.png")

            ctx.close()
            browser.close()
    finally:
        # 无论如何都要关掉静态服务，不然脚本异常退出时端口会一直被占
        httpd.shutdown()


if __name__ == "__main__":
    main()