# 08 Playwright 端到端与等待策略

E2E 测试绝大多数时候不是"写不出来"，是**写出来了但不稳**。

跑三次，两次过，一次挂在某条等待上。然后你加 `sleep(3)`，好像好了。过两周又挂。最后这条用例被 skip。

这一篇讲的就是怎么彻底避开这条路。

## 一、E2E 到底在测什么

先明确它和接口测试的分工：

| | 接口测试 | E2E |
|---|---|---|
| 测什么 | 每个接口各自的正确性 | 整条链路真的通不通 |
| 快不快 | 12 个用例 3 秒 | 11 个用例 100 秒 |
| 能抓到 | 逻辑错误、校验缺失 | 前端调错接口、字段名拼错、CORS 配错、DOM 选择器改了 |

接口测试能保证"后端是对的"，但不能保证"页面调的是对的"。

比如：前端把 `day` 拼成了 `date`，后端 Pydantic 会返回 422，接口测试全绿（因为它发的是 `day`），而线上什么都不工作。**这种 bug 只有 E2E 能抓。**

所以两层都要有，但在比例上：**接口测试写多，E2E 写少而精。** E2E 只覆盖"最关键的几条用户路径"，不要试图用它测所有分支——太慢，也不稳。

## 二、这个页面里所有的"异步"

理解等待的前提，是先数清楚有多少东西是异步的：

| 异步的东西 | 大概耗时 | 信号 |
|---|---|---|
| 字体下载（Ma Shan Zheng，几 MB 中文字库） | 0.5~3 秒 | `document.fonts` |
| 逐字浮现动画 | 1~2 秒 | 无明确信号 |
| 点情绪 → 换页 | 立即 | `.answer:not(.hide)` |
| 生成同步码（网络） | 0.1~2 秒 | `#codeval` 有内容 |
| 上传记录（网络） | 0.1~2 秒 | `#synctext` 出现"码生成好了" |
| canvas 画图（900×1200 + 文字 + 纸纹） | 1~15 秒 | `#shot` 的 `naturalWidth === 900` |
| 面板弹出过渡动画 | 0.3 秒 | `.hide` 被移除 |

七个。每一个都可能成为"偶发失败"的来源。

## 三、四种等待，用对地方

Playwright 提供的手段不多，但够用。

### 1. `wait_for_selector` — 等元素出现

```python
page.wait_for_selector("#answer:not(.hide)", timeout=5000)
```

用于"点完之后页面要切到另一屏"。

注意选择器用的是 `:not(.hide)` 而不是 `#answer`。因为这个元素**一直都在**，只是被 `display:none` 藏起来了。`wait_for_selector("#answer")` 会立刻通过（元素在 DOM 里），等于没等。

> 这是 E2E 第一个大坑：**"元素存在"和"元素可见"是两件事。** `wait_for_selector` 默认等的是"attached"（在 DOM 里），要等可见得用 `state="visible"` 或者像这里一样用选择器表达可见性。

### 2. `wait_for_function` — 等某个条件成立

```python
page.wait_for_function(
    "() => { const q = document.getElementById('quote');"
    " return q && q.textContent.trim().length > 5; }",
    timeout=8000,
)
```

这是最灵活的一种：写一个返回布尔值的 JS 函数，Playwright 会反复执行到它返回 true。

用于"等一个值达到某个状态"，尤其是没有 DOM 事件可以听的情况。

### 3. `wait_for_timeout` — 硬等

```python
page.wait_for_timeout(1800)   # 让逐字动画走完
```

这是唯一"不优雅"的手段，但在**动画没有结束信号**时是唯一选择。

用它的前提是：**你知道为什么没法等信号**，而不是"懒得想"。

这里的逐字动画是 `setTimeout` 一个个加字符，没有 `animationend` 事件（不是 CSS 动画），所以确实没法等。1800ms 是按最长话术估的。

> 用 `wait_for_timeout` 的地方，一定要写注释说明"为什么不能用别的方式"。否则半年后有人看到它，会以为写的人偷懒。

### 4. `expect` 的自动重试（这个项目没用）

Playwright 的 `expect(locator).to_have_text(...)` 会**自动重试 5 秒**，比手写 `wait_for_*` 简洁。

这个项目没引入 `expect`，因为想保持"每一处等待都写明白"的风格。**在真实项目里，`expect` 是更好的选择**——它更短、更不容易写错。这里的做法偏教学，不是最佳实践。

## 四、最值钱的一条：等确定的值，不等"有东西"

```python
page.wait_for_function(
    """() => {
        const img = document.getElementById('shot');
        // 初始是 1x1 占位图，naturalWidth 也是 1，必须等真卡片（900）
        return img && img.complete && img.naturalWidth === 900;
    }""",
    timeout=25000,
)
```

这里有个真实的坑：

`#shot` 这个 `<img>` 一开始的 `src` 是一个 1×1 的透明 GIF 占位图（为了让布局不塌）。**它的 `naturalWidth` 是 1，不是 0。**

所以如果写：

```python
page.wait_for_function("() => document.getElementById('shot').naturalWidth > 0")
```

它在**第一毫秒就通过了**——1 > 0 成立。然后你拿到一张 1×1 的图去做断言，报"尺寸不对，期望 900×1200，实际 1×1"，而你会以为是 canvas 坏了。

正确做法是等那个**确定的、唯一正确的值**：`=== 900`。

这条可以推广成一条规则：

> **等待条件要写成"目标状态"（===），不要写成"非初始状态"（>、!= null、存在）。**
>
> 前者在满足时一定是对的；后者可能在"过渡状态"就满足了。

### 同样的坑，在同步那块又出现一次

```python
a.click("#newcode")
# ① 等码出现
a.wait_for_function(
    "() => document.getElementById('codeval').textContent.trim().length >= 8",
    timeout=20000,
)
# ② 等"码生成好了"这句提示
a.wait_for_function(
    "() => document.getElementById('synctext').textContent.includes('码生成好了')",
    timeout=20000,
)
```

为什么要等两次？

因为页面里的流程是：

1. 请求 `POST /api/code` → 拿到码
2. **立刻把码显示出来**（用户想马上看到）
3. 然后**才开始把本地记录上传**到云端

所以"码出现"的时候，上传还在跑。这时候去查云端，会读到空表，然后断言"云端记录数不对：{}"——而且**这个失败是随机的**，取决于网速。

第二个等待等的是"上传完成"的提示文案。这才是真正的"事情做完了"。

> **界面上出现了 ≠ 事情做完了。** 这是 E2E 里最常见的一类假通过/假失败。判断方法：问一句"此刻如果立刻去查数据库，数据一定在吗？"如果答案不是"一定"，就还得再等。

## 五、跨设备是怎么模拟的

```python
def test_sync_code_carries_records_to_another_device(make_page, api_url):
    a = make_page()        # 设备 A
    ...
    b = make_page()        # 设备 B（全新的 context）
```

`make_page()` 每次调都 `browser.new_context()`，也就是**新的 localStorage、新的 cookie、新的缓存**。

等于两台完全独立的手机。

### 中间那个"直查后端"是关键

```python
with urllib.request.urlopen(f"{api_url}/api/moods/{code}", timeout=5) as r:
    days = json.loads(r.read())["days"]
assert len(days) == 1, f"云端记录数不对：{days}"
```

为什么不直接看 B 有没有显示，而要绕过去查接口？

因为如果只看 B 显示了数据，**可能是 A 和 B 其实共享了 localStorage**（测试自己写错了），而不是后端真的通了。

直查接口能排除这种"假通过"。这是**用一个独立的观察渠道去验证**——不信被测系统自己报告的结果。

### 先证明 B 是空的

```python
b = make_page()
_open_sync(b)
assert b.eval_on_selector_all("#moodgrid .dot", "els => els.length") == 0
```

这行断言很容易被省略（"反正 B 是新建的，肯定是空的"）。

但它是**必要的**：如果哪天 `make_page` 的实现变了（比如为了性能改成共用 context），这条断言会立刻红。没有它，测试会一路绿灯，但测的东西已经不对了。

> **先断言前置条件，再断言结果。** 否则"通过"可能只是因为起点就不对。

## 六、用几何断言，不用"看起来对不对"

```python
def test_quote_stays_inside_card(make_page):
    """回归：线上曾经把整句话压成一行、冲出卡片边界。"""
    box = page.evaluate("""() => {
        const q = document.getElementById('quote');
        const card = q.closest('.quotecard');
        const qr = q.getBoundingClientRect(), cr = card.getBoundingClientRect();
        return {
            overflowX: q.scrollWidth - q.clientWidth,
            leftGap: qr.left - cr.left,
            rightGap: cr.right - qr.right,
        };
    }""")
    assert box["overflowX"] <= 1
    assert box["leftGap"] >= -1 and box["rightGap"] >= -1
```

这条用例守的是一个真实线上 bug：文字被压成一行，冲出卡片。

注意它**没有**检查"文字有几行"。因为"几行"是设计问题，会变；而"字有没有跑出框"是硬性错误，永远不会变。

三个量都是几何的：
- `overflowX`：内容宽度超出可视宽度多少
- `leftGap` / `rightGap`：左右边缘的距离，负数就是溢出

容差 1px：浏览器亚像素渲染会差零点几像素，卡死 0 会误报。

> **可测试性的关键：把"视觉正确"翻译成"可量化的几何事实"。** "看起来对"没法断言，"溢出 0px"可以。

## 七、用需求的原话给测试命名

```python
def test_wrong_code_is_rejected(make_page):
def test_local_records_survive_reload(make_page):
def test_sync_code_carries_records_to_another_device(make_page, api_url):
```

对比一下常见命名：

- `test_applycode_2`  ❌
- `test_returns_404_for_invalid_code`  😐
- `test_wrong_code_is_rejected`  ✅

第三个好在：半年后看报告，你立刻知道**这个功能是为了什么存在的**。

而且命名会反过来影响断言——当你试着用一句话说清"这个用例在保证什么"，你会发现自己到底该断言什么。如果说不清，说明这个用例定位不清楚。

## 八、`test_wrong_code_is_rejected` 的两个断言

```python
page.wait_for_function(
    "() => document.getElementById('synctext').textContent.includes('查不到')",
    timeout=15000,
)
assert page.evaluate("() => localStorage.getItem('healing_code_v1')") is None
```

第一个断言：界面上说了"查不到"。
第二个断言：**没有偷偷把错码存下来**。

第二个才是重点。只提示错误、但把码写进 localStorage 的话，用户下次打开会自动去同步一个不存在的东西，页面一直转圈。

这类"失败但留下了脏状态"的 bug，比直接报错难查十倍。

> 测失败路径时，除了"有没有提示"，还要测"**有没有留下不该留的东西**"。这是失败处理里最容易漏的一半。

## 九、`test_save_produces_a_card_image` 的细节

```python
size = page.evaluate("""() => { const i = document.getElementById('shot');
           return {w: i.naturalWidth, h: i.naturalHeight, src: i.src.slice(0, 12)}; }""")
assert (size["w"], size["h"]) == (900, 1200)
assert size["src"].startswith("blob:") or size["src"].startswith("data:image")
```

三个断言：

1. **尺寸正好 900×1200** —— 不是"大概"，是精确。尺寸是这个功能的契约：发朋友圈的竖图。
2. **src 是 blob 或 data** —— 两种都合法（`toBlob` 和 `toDataURL` 各对应一种），但必须是其中之一。如果哪天有人改成"塞一个固定的图片 URL"，这条会红。
3. src 只取前 12 个字符比较——因为完整的 blob URL 是随机的，没法断言具体值。**断言"形状"而不是"具体值"**，这是处理随机内容的标准做法。

## 十、速度和数量的取舍

| | 用例数 | 耗时 |
|---|---|---|
| 接口测试 | 12 | 3 秒 |
| E2E | 11 | 40 秒 |
| 截图脚本 | 4 张图 | 30 秒 |

E2E 慢在：起服务（2 秒）+ 起浏览器（2 秒）+ 每条用例的字体加载和动画等待。

所以 E2E **不能覆盖所有分支**。它只覆盖：

1. 首屏能打开、三个入口在
2. 三种情绪各自能出话术
3. 话术不溢出（回归）
4. 存图能出 900×1200
5. 心情页 28 格、今天高亮唯一
6. 选情绪留下痕迹
7. 跨设备同步（最重要）
8. 错码被拒
9. 刷新不丢记录

九条路径，覆盖了"用户会做的所有主要动作"。

**没覆盖的**（故意的）：每种情绪的每一句话术、同步合并的时间戳比较、限流、各种边界。这些在接口测试或纯逻辑层测更划算。

## 十一、跑法

```powershell
# 只跑 E2E
.\server\.venv\Scripts\python.exe -m pytest tests/e2e -q

# 跑全部
.\server\.venv\Scripts\python.exe -m pytest -q

# 看着跑（每条用例一行）
.\server\.venv\Scripts\python.exe -m pytest tests/e2e -v
```

想要可视化调试，把 `headless=True` 改成 `False`，浏览器会真的弹出来，你能看见它在点。

## 可以自己动手验证的地方

1. **复现"等错了"的 bug**：把 `naturalWidth === 900` 改成 `> 0`，跑 `test_save_produces_a_card_image`。看它是不是变成"有时过有时挂"。

2. **复现 CORS 坑**：把 `main.py` 的 `allow_methods` 里删掉 `"PUT"`，跑 E2E。看是哪几条挂了、报什么错。

3. **验证 context 隔离**：把 `new_context()` 换成 `browser.new_page()`，跑同步那条用例。

4. **看等待的必要性**：把 `_pick_tone` 里的 `wait_for_timeout(1800)` 删掉，连跑五次，看 `test_each_tone_gives_a_quote` 里数 span 那条断言会不会偶发失败。

## 一句话总结

E2E 不稳，几乎总是两个原因：**等错了东西**（等"有"而不是等"对"），或者**没等完就断言**（界面出现了但事情没做完）。这两条都不是 Playwright 的知识，是"想清楚这个页面到底有几个异步"的功夫。而一旦想清楚了，E2E 会变得非常可靠——这套 11 条用例在多次改动后跑了几十遍，没有一次随机挂。