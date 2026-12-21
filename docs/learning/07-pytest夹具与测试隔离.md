# 07 pytest 夹具与测试隔离

这一篇讲测试里最容易被忽略、但决定"测试能不能长期用"的东西：**隔离**。

先说结论：**一个有共享状态的测试套件，早晚会变成没人敢动的垃圾。** 因为它会随机挂，而随机挂的测试最后一定会被人加 `@pytest.mark.skip`。

## 一、隔离到底在隔离什么

这里有三种"状态"要隔开：

| 状态 | 在哪 | 隔离手段 |
|---|---|---|
| 数据库 | `server/heal.db` 这个文件 | 每个用例一个临时库 |
| 进程内存 | 模块级变量、`_hits` 限流表 | 每个用例重新导入模块 |
| 浏览器 localStorage | 页面存储 | 每个用例一个新 context |

漏掉任何一个，就会出现"单独跑能过、一起跑就挂"。

## 二、接口测试的隔离：三行代码

```python
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    sys.modules.pop("main", None)
    main = importlib.import_module("main")
    main.init_db()
    with TestClient(main.app) as c:
        yield c
    sys.modules.pop("main", None)
```

这三行是核心，逐个解释。

### `monkeypatch.setenv("DB_PATH", ...)`

`main.py` 里是这么读数据库路径的：

```python
def db_path() -> str:
    return os.getenv("DB_PATH", "heal.db")
```

**这个函数是把"路径"做成环境变量的唯一理由**：让测试能把它指到别处。

如果当初写死了 `heal.db`，那测试就只能连开发时用的那个库——跑一次测试，自己的记录全被写脏了。**"可配置"不是为了灵活，是为了可测。**

`tmp_path` 是 pytest 内置的：每个用例给一个全新的临时目录，用完自动删。用 `tmp_path / "test.db"` 就保证了**每个用例一个空库**。

`monkeypatch` 也是内置的：它在用例结束后**自动还原**环境变量。不用写 try/finally。

### `sys.modules.pop("main", None)`

这一行最不直观，但最必要。

Python 的 `import` 有缓存：第二次 `import main` 不会重新执行模块代码，直接返回 `sys.modules` 里那个。

`main.py` 在**模块级**调了 `init_db()`：

```python
init_db()      # 文件末尾，模块级
```

如果不 pop，第二次导入拿到的是上一次的对象，它内部的 `db_path()` 早就读过了旧的环境变量……实际上 `db_path()` 是每次调用才读 env，所以这个问题不大。

真正的问题是：**模块级变量会跨用例保留**。比如限流表：

```python
_hits: dict[str, list[float]] = defaultdict(list)
```

这个字典在模块被导入时创建。如果不 pop，跑完 20 个建码用例之后，`_hits` 里已经攒了 20 条记录——第 21 个用例可能就被 429 拦住了。

（现在 12 个用例没到 20，所以还没暴露。但这属于"今天侥幸过"的类型，必须修。）

### `importlib.import_module` 而不是 `import`

```python
main = importlib.import_module("main")
```

因为 `main` 是运行时才决定的（pop 过之后必须重新走一遍导入流程），不能用静态的 `import main`——那个只在文件顶部执行一次。

### `with TestClient(...)`

`TestClient` 当上下文管理器用，会触发 FastAPI 的 lifespan（启动/关闭事件）。这个项目没写 lifespan，但养成习惯没坏处——以后加了启动逻辑（比如建连接池），测试会自动跑到。

## 三、为什么是 `scope="function"`（默认）

```python
@pytest.fixture()        # 默认 scope="function"
```

每个用例都重建一次 client。跑 12 个用例就要建 12 个数据库。

看起来浪费，但这是**正确的浪费**：

- `scope="session"`：一个库跑完所有用例。前一个用例写的记录会污染后一个。
- `scope="function"`：每个用例一个干净世界。慢一点，但结果可信。

**测试的第一要求是"结果可信"，不是"跑得快"。** 一个 3 秒但会骗你的测试，不如一个 10 秒但说真话的。

对比一下 E2E 那边（第 08 篇）：浏览器用 `scope="session"`，因为起浏览器要几秒；但 `make_page` 用 `function`，因为每个用例要干净的 localStorage。**贵的资源共享，脏的状态隔离——这是选择 scope 的判断标准。**

## 四、E2E 的隔离：真进程 + 随机端口

```python
@pytest.fixture(scope="session")
def api_url(tmp_path_factory) -> str:
    port = _free_port()
    env = dict(os.environ)
    env["DB_PATH"] = str(tmp_path_factory.mktemp("db") / "test.db")
    proc = subprocess.Popen(
        [str(VENV_PY), "-m", "uvicorn", "main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(SERVER_DIR), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ...
```

这里跟接口测试有本质区别：**真的起了一个 uvicorn 进程。**

为什么不用 TestClient？因为 CORS。

`TestClient` 是在同一个进程里"假装发请求"，走的是 ASGI 内部调用——**根本没有跨域这回事**，CORS 中间件不生效。

而真实场景里，页面和接口在不同域名，浏览器会先发 `OPTIONS` 预检。想测这个，就必须有真进程 + 真浏览器。

### `_free_port()`

```python
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
```

bind 到端口 0，系统分配一个空闲端口。

为什么不能写死 8010？因为**你本地可能正开着后端调试**。写死就会撞车，测试报"端口被占用"，而你会以为是代码问题。

> 这条经验值钱：**测试里的端口一律用 0，不要写死。** 包括静态服务器。

### `_wait_http`：不要 sleep

```python
def _wait_http(url: str, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status < 500:
                    return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(...)
```

uvicorn 从进程启动到能响应，要几百毫秒到几秒。`sleep(3)` 在快机器上白等，在慢机器上不够。

轮询 `/health` 是两头都不吃亏的写法。

判断条件是 `status < 500` 而不是 `== 200`：这里只关心"服务活着"，4xx 也算活着。**校验业务正确性是后面各用例的事，别在这里混进去。**

### 静态服务器

```python
handler = functools.partial(_QuietHandler, directory=str(ROOT))
httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
```

页面要用 `http://` 打开，不能用 `file://`。原因：`file://` 下的 localStorage、fetch、canvas 导出的安全策略都和 `http://` 不同。用 `file://` 测出来的"通过"不能代表真实环境。

`daemon=True`：线程随主进程死，不会拖住 pytest 退出。

## 五、浏览器隔离：`new_context` = 新设备

```python
@pytest.fixture
def make_page(browser, page_base, api_url):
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
```

关键在 `browser.new_context()`。

Playwright 里：
- `browser.new_page()` → 共用默认 context，**共用 localStorage 和 cookie**
- `browser.new_context()` → 全新的隔离环境，**localStorage 是空的**

所以每次 `make_page()` 等于**一台新手机**。

这正是同步码功能需要测试的场景："在 A 设备存了记录，拿码去 B 设备能看到吗？"

如果所有用例共用一个 context，localStorage 会串——测"新设备"的那条用例永远是假通过（因为 B 一开始就有数据）。

### `yield` 之后统一 close

```python
yield _open
for c in contexts:
    c.close()
```

不关的话，几十个 context 堆在一个浏览器里，内存会涨到影响后面的用例——**表现为"跑到最后几条开始超时"**，而且很难归因。

## 六、`parametrize`：一个用例变成三个

```python
@pytest.mark.parametrize("tone", list(TONES))
def test_each_tone_gives_a_quote(make_page, tone):
```

跑出来是三条独立的用例：`test_each_tone_gives_a_quote[tired]`、`[wronged]`、`[praise]`。

好处：
- 报告里直接看出是哪个 tone 挂了
- 一条挂了不影响另外两条继续验证

如果在函数里 for 循环三次，第一个失败就中断，后面两个根本没测。

**原则：当"数据不同"而"逻辑相同"时，用 parametrize；当"步骤不同"时，写多个用例。**

## 七、测试该写多少条

这个项目：12 个接口用例 + 11 个 E2E 用例。

接口用例的清单是这么铺的：

| 类型 | 例子 |
|---|---|
| 正常走通 | put_then_get、many_days |
| 每个参数各自的非法值 | bad_tone、bad_day |
| 不存在的资源 | unknown_code_404 |
| 资源之间的隔离 | two_codes_isolated |
| 幂等 | write_is_idempotent |
| 覆盖写入 | overwrite_same_day |
| 探活 | health |

这个清单可以当模板用：**正常 1 条 + 每个参数 × 非法值 + 边界（不存在/空/超长）+ 隔离（A 不影响 B）+ 幂等。**

E2E 的清单是按"用户的话"铺的，见第 08 篇。

## 八、一个真实的教训

在给这个项目加注释的过程中，有一次编辑误删了三个常量：

```js
const MOOD_KEY = 'healing_mood_v1';
const CODE_KEY = 'healing_code_v1';
const moodEl = document.getElementById('mood');
```

还造成 `keyOf` 被定义了两次。

**是测试立刻抓到了**：11 个 E2E 用例全红，`shot.py` 语法体检也报错。如果当时没有这套测试，这个 bug 会一直留到线上——表现是"记录存不下来"，而且因为 `try/catch` 吞掉了异常，控制台上什么都看不到。

这件事说明：**测试的最大价值不是"证明代码对"，是"让你敢改代码"。** 没有测试的时候，你会不想动那段能跑的代码，哪怕它很丑。有测试的时候，改完跑一遍，5 分钟就知道有没有搞坏。

## 可以自己动手验证的地方

1. **制造污染**：把 `client` fixture 的 `scope` 改成 `"session"`，跑一遍。看 `test_two_codes_isolated` 或者 `test_clear` 会不会挂——这就是隔离在做的事。

2. **验证 pop 的必要性**：注释掉 `sys.modules.pop("main", None)`，然后写个用例连发 25 次建码，看会不会在第 21 次拿到 429。

3. **验证 context 隔离**：把 `new_context()` 改成 `browser.new_page()`，跑 `test_sync_code_carries_records_to_another_device`。看 B 设备是不是一打开就有数据（因为共用了 localStorage）。

4. **看 fixture 的执行顺序**：在 `client` 里加一句 `print("建库")`，跑 `pytest -s`，看每个用例是不是都打了一次。

## 一句话总结

测试隔离的本质是**"每个用例都要能单独跑，并且结果不依赖别人跑过什么"**。做到这一点的三个手段：临时库（文件隔开）、重新导入（内存隔开）、新 context（浏览器隔开）。少任何一个，你的测试套件就会在某天开始随机挂，然后被人一个个 skip 掉——**那才是测试真正死掉的时候。**