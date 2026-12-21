"""页面端到端测试：从“选情绪”一路走到“另一台设备看到记录”。

跑法（在项目根目录）：
    .\\server\\.venv\\Scripts\\python.exe -m pytest tests/e2e -v
"""

from __future__ import annotations

import json
import urllib.request

import pytest

TONES = {"tired": "我累了", "wronged": "有点委屈", "praise": "想被夸一句"}


def _pick_tone(page, tone: str) -> None:
    """点一个情绪，等话术逐字打完。"""
    page.click(f'.choice[data-tone="{tone}"]')
    page.wait_for_selector("#answer:not(.hide)", timeout=5000)
    page.wait_for_function(
        "() => { const q = document.getElementById('quote');"
        " return q && q.textContent.trim().length > 5; }",
        timeout=8000,
    )
    page.wait_for_timeout(1800)              # 让逐字动画走完


def _open_mood(page) -> None:
    page.click("#openmood")
    page.wait_for_selector("#mood:not(.hide)", timeout=5000)


def _open_sync(page) -> None:
    _open_mood(page)
    page.click("#opensync")
    page.wait_for_selector("#syncsheet:not(.hide)", timeout=5000)


def test_home_offers_three_tones(make_page):
    page = make_page()
    for tone in TONES:
        assert page.is_visible(f'.choice[data-tone="{tone}"]'), f"缺少「{TONES[tone]}」入口"
    assert page.text_content("#todaytext").strip(), "今天的一句是空的"


@pytest.mark.parametrize("tone", list(TONES))
def test_each_tone_gives_a_quote(make_page, tone):
    page = make_page()
    _pick_tone(page, tone)
    quote = page.text_content("#quote").strip()
    assert len(quote) >= 8, f"{tone} 的话术太短：{quote}"
    # 页面上的文字必须是逐字 span，而不是整块塞进去（动效依赖它）
    assert page.eval_on_selector_all("#quote span", "els => els.length") > 5


def test_quote_stays_inside_card(make_page):
    """回归：线上曾经把整句话压成一行、冲出卡片边界。"""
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
    page = make_page()
    _open_mood(page)
    assert page.eval_on_selector_all("#moodgrid .cell", "els => els.length") == 28
    assert page.eval_on_selector_all("#moodgrid .cell.todayc", "els => els.length") == 1


def test_picking_a_tone_leaves_a_mark(make_page):
    page = make_page()
    _pick_tone(page, "praise")
    _open_mood(page)
    assert page.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 1
    assert page.text_content("#moodsum").strip(), "总结是空的"


def test_sync_code_carries_records_to_another_device(make_page, api_url):
    """A 设备生成码并留下记录，B 设备输码后应当看到它。"""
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
    page = make_page()
    _pick_tone(page, "wronged")
    page.reload(wait_until="load")
    _open_mood(page)
    assert page.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 1