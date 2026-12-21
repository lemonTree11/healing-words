"""页面端到端测试：从“选情绪”一路走到“另一台设备看到记录”。

跑法（在项目根目录）：
    .\\server\\.venv\\Scripts\\python.exe -m pytest tests/e2e -v

读这个文件时，可以留意两件事，比记住每条断言更有用：

一、每条用例都在回答一个"用户的话"，而不是在回答一个"函数的话"。
    test_wrong_code_is_rejected 测的不是 applycode() 的返回值，
    而是"用户输错码，会不会被骗着以为成功了"。
    用需求的原话给测试命名，半年后回来看还知道它为什么存在。

二、几乎每次交互后面都跟着一个 wait_for_*。
   这不是啰嗦，是 E2E 唯一的稳定办法：页面是异步的（逐字动画、fetch、
   canvas 转图都要时间），不等待就断言，等于在赌机器够快。
   详见各处的注释。
"""

from __future__ import annotations

import json
import urllib.request

import pytest

TONES = {"tired": "我累了", "wronged": "有点委屈", "praise": "想被夸一句"}


def _pick_tone(page, tone: str) -> None:
    """点一个情绪，等话术逐字打完。

    三步等待，每一步都在等一个不同阶段：
      1. wait_for_selector("#answer:not(.hide)") —— 等回答区从隐藏变可见
         （用类名判断，因为页面是靠 .hide 切显示，不是靠 display 直接改内联样式）
      2. wait_for_function(len > 5) —— 等文字开始被写进去。
         为什么是 >5 而不是 >0？因为第一个字出现时就开始成立了，
         这时候就去数 span 个数会数不够。
      3. wait_for_timeout(1800) —— 硬等动画走完。

    第三步是这里唯一"不优雅"的地方，但它是必要的妥协：
    逐字动画是 CSS/JS 按字数 × 每字间隔在跑，没有"动画结束"的信号可等。
    1800ms 是按最长话术估出来的上限。如果以后话术变长，这个数要跟着调
    —— 这是这份测试里唯一一个"改内容要回来改测试"的地方，值得记一笔。
    """
    page.click(f'.choice[data-tone="{tone}"]')
    page.wait_for_selector("#answer:not(.hide)", timeout=5000)
    page.wait_for_function(
        "() => { const q = document.getElementById('quote');"
        " return q && q.textContent.trim().length > 5; }",
        timeout=8000,
    )
    page.wait_for_timeout(1800)              # 让逐字动画走完


def _open_mood(page) -> None:
    """打开心情记录页。"""
    page.click("#openmood")
    page.wait_for_selector("#mood:not(.hide)", timeout=5000)


def _open_sync(page) -> None:
    """打开同步码面板。

    注意它先调 _open_mood —— 同步入口藏在心情页里面，不在首页。
    这种"一步套一步"的路径，是 E2E 最容易失效的地方：
    以后谁把同步按钮挪到别处，这里会立刻红，正好提醒去改。
    """
    _open_mood(page)
    page.click("#opensync")
    page.wait_for_selector("#syncsheet:not(.hide)", timeout=5000)


def test_home_offers_three_tones(make_page):
    """首屏三个入口都在，今日一句不能是空的。

    "今日一句"是纯前端算的（按日期做 FNV 哈希选一句），不依赖后端。
    所以它为空通常意味着 JS 报错了 —— 这条用例顺带守住了"JS 没崩"。
    """
    page = make_page()
    for tone in TONES:
        assert page.is_visible(f'.choice[data-tone="{tone}"]'), f"缺少「{TONES[tone]}」入口"
    assert page.text_content("#todaytext").strip(), "今天的一句是空的"


@pytest.mark.parametrize("tone", list(TONES))
def test_each_tone_gives_a_quote(make_page, tone):
    """三种情绪各自都要能出话术。

    用 parametrize 而不是在一个用例里循环三次，好处是：
    挂了的时候报告里直接写清楚是哪个 tone 挂的，
    而且一条挂了不影响另外两条继续验证。
    """
    page = make_page()
    _pick_tone(page, tone)
    quote = page.text_content("#quote").strip()
    assert len(quote) >= 8, f"{tone} 的话术太短：{quote}"
    # 页面上的文字必须是逐字 span，而不是整块塞进去（动效依赖它）
    # 这条断言防的是"有人图省事改成 textContent 一次性赋值"，
    # 那样话术还在、内容也对，但逐字浮现的效果没了 —— 光看文字测不出来
    assert page.eval_on_selector_all("#quote span", "els => els.length") > 5


def test_quote_stays_inside_card(make_page):
    """回归：线上曾经把整句话压成一行、冲出卡片边界。

    这是"用测试锁住一个真实线上 bug"的典型写法。
    根因是 .quotebox > .quote 用了 flex，flex 子项的 min-width 默认是 auto，
    长文本不肯换行，直接把卡片撑破。

    这里不检查"有没有换行"，而是检查三个可量化的几何事实：
      overflowX  —— 内容宽度超出可视宽度多少（横向溢出）
      leftGap / rightGap —— 文字左右边缘离卡片边缘的距离（负数=溢出）
    为什么用几何而不是行数？因为"几行"是设计问题会变，
    "字有没有跑出框"是硬性错误，永远不会变。

    容差 1px：浏览器亚像素渲染会差零点几像素，卡死 0 会误报。
    """
    page = make_page()
    _pick_tone(page, "tired")
    box = page.evaluate(
        """() => {
            const q = document.getElementById('quote');
            const card = q.closest('.quotecard');
            const qr = q.getBoundingClientRect(), cr = card.getBoundingClientRect();
            return {
                overflowX: q.scrollWidth - q.clientWidth,
                leftGap: qr.left - cr.left,
                rightGap: cr.right - qr.right,
                lines: Math.round(qr.height / parseFloat(getComputedStyle(q).lineHeight || '1'))
            };
        }"""
    )
    assert box["overflowX"] <= 1, f"文字横向溢出 {box['overflowX']}px"
    assert box["leftGap"] >= -1 and box["rightGap"] >= -1, "文字超出卡片"


def test_save_produces_a_card_image(make_page):
    """存图：点一下必须真产出一张 900×1200 的图。

    这里藏着本项目最值得记的一个坑，注释就写在等待条件里：
    #shot 的初始 src 是 1×1 的占位 GIF，它的 naturalWidth 是 1 而不是 0。
    所以"等 naturalWidth > 0"这种写法会立刻通过 —— 图还没生成就往下走了，
    后面再断言尺寸就会拿 1×1 去比，或者随机挂。

    正确做法是等 naturalWidth === 900，也就是等"真正那张卡片"到位。
    这个原则可以通用：等一个确定的目标值，而不是等"大于零"。

    超时给到 25 秒：canvas 画字要先加载字体（手写体是几 MB 的中文字库），
    第一次冷启动在这台机器上实测要十几秒。给紧会假挂。

    断言 src 是 blob: 或 data: —— 两种都合法（toBlob 和 toDataURL 各对应一种），
    但必须至少是其中一种，否则说明是把图片当成某个固定 URL 塞进去的。
    """
    page = make_page()
    _pick_tone(page, "wronged")
    page.click("#save")
    page.wait_for_selector("#sheet:not(.hide)", timeout=10000)
    page.wait_for_function(
        """() => {
            const img = document.getElementById('shot');
            // 初始是 1x1 占位图，naturalWidth 也是 1，必须等真卡片（900）
            return img && img.complete && img.naturalWidth === 900;
        }""",
        timeout=25000,
    )
    size = page.evaluate(
        """() => { const i = document.getElementById('shot');
                   return {w: i.naturalWidth, h: i.naturalHeight, src: i.src.slice(0, 12)}; }"""
    )
    assert (size["w"], size["h"]) == (900, 1200), f"卡片尺寸变了：{size}"
    assert size["src"].startswith("blob:") or size["src"].startswith("data:image")


def test_mood_page_shows_four_weeks(make_page):
    """28 格 = 最近四周，而且"今天"那一格有且只有一条。

    断言 todayc 的数量是 1，不只是"存在"：
    如果日期比较写错（比如把时区算成 UTC），
    在晚上 8 点之后跑测试，"今天"会同时命中两格，或者一格都不命中。
    这条正好能抓到时区类 bug —— 这也是代码里 keyOf() 那段注释存在的原因。
    """
    page = make_page()
    _open_mood(page)
    assert page.eval_on_selector_all("#moodgrid .cell", "els => els.length") == 28
    assert page.eval_on_selector_all("#moodgrid .cell.todayc", "els => els.length") == 1


def test_picking_a_tone_leaves_a_mark(make_page):
    """选了情绪之后，心情页上要留下一个点，并且底部总结不能是空的。

    这一步验证的是"选情绪 → 写 localStorage → 心情页读出来"这条纯前端的链路，
    和后端完全无关。所以它挂了，问题一定在页面里，不用去查服务。
    """
    page = make_page()
    _pick_tone(page, "praise")
    _open_mood(page)
    assert page.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 1
    assert page.text_content("#moodsum").strip(), "总结是空的"


def test_sync_code_carries_records_to_another_device(make_page, api_url):
    """A 设备生成码并留下记录，B 设备输码后应当看到它。

    这是整个项目最重要的一条用例 —— 同步码的价值全在这里。
    它的结构值得单独讲，因为它是"跨设备"类测试的标准套路：

      A 设备操作 → 用 HTTP 直查后端，确认数据真落了库 → 
      新开一个 context 当 B 设备 → 输码 → 看 B 是否拿到。

    中间那步"直查后端"是很多测试会漏掉的关键：
    如果只看 B 看到了数据，可能是 A 和 B 其实共享了 localStorage
    （测试自身写错了），而不是后端真的通了。直查接口能排除这种假通过。

    两处等待都有具体原因：
      第一处等码出现（>=8 字符）—— 建码是个网络请求。
      第二处等"码生成好了"这句提示 —— 因为码一出现，页面的"上传记录"
      其实还在后面跑。不等它落定就去查云端，会读到空表。
      这种"界面上出现了 ≠ 事情做完了"的坑，是 E2E 里最常见的一类。

    B 设备先断言"点数是 0"：
    先证明它真是个干净的新设备，再去证明同步把数据带过来了。
    少了这个前置断言，即使 B 一开始就有数据（环境没隔离），测试也会假通过。

    最后断言 localStorage 里存了码：
    这是"下次打开还记得"的基础，如果只存在内存里，刷新就白输了。
    """
    a = make_page()
    _pick_tone(a, "tired")
    _open_sync(a)
    a.click("#newcode")
    a.wait_for_function(
        "() => document.getElementById('codeval').textContent.trim().length >= 8",
        timeout=20000,
    )
    # 码出现时上传还在跑，等它落定再查云端，否则会读到空
    a.wait_for_function(
        "() => document.getElementById('synctext').textContent.includes('码生成好了')",
        timeout=20000,
    )
    code = a.text_content("#codeval").strip()
    assert len(code) == 9 and code[4] == "-", f"码格式不对：{code}"

    # 云端确实存下了这一天
    with urllib.request.urlopen(f"{api_url}/api/moods/{code}", timeout=5) as r:
        days = json.loads(r.read())["days"]
    assert len(days) == 1, f"云端记录数不对：{days}"

    b = make_page()                          # 全新的上下文 = 另一台设备
    _open_sync(b)
    assert b.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 0
    b.fill("#codeinput", code)
    b.click("#applycode")
    b.wait_for_function(
        "() => document.getElementById('synctext').textContent.includes('接通')",
        timeout=15000,
    )
    assert b.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 1
    assert b.evaluate("() => localStorage.getItem('healing_code_v1')") == code


def test_wrong_code_is_rejected(make_page):
    """输错码必须明确说"查不到"，而且不能偷偷把错码记下来。

    后半句才是重点：只提示错误、但把码写进了 localStorage 的话，
    用户下次打开会自动去同步一个不存在的东西，页面一直转圈。
    这类"失败但留下了脏状态"的 bug，比直接报错难查得多。
    """
    page = make_page()
    _open_sync(page)
    page.fill("#codeinput", "ZZZZ-ZZZZ")
    page.click("#applycode")
    page.wait_for_function(
        "() => document.getElementById('synctext').textContent.includes('查不到')",
        timeout=15000,
    )
    assert page.evaluate("() => localStorage.getItem('healing_code_v1')") is None


def test_local_records_survive_reload(make_page):
    """刷新页面记录还在 —— 这是"本地优先"设计的底线。

    这条用例看着朴素，但它守着一个产品决定：
    这个页面不登录、不依赖网络也能用。localStorage 写失败了，
    用户一刷新就丢光，那种体验比"没有同步功能"糟得多。
    """
    page = make_page()
    _pick_tone(page, "wronged")
    page.reload(wait_until="load")
    _open_mood(page)
    assert page.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 1