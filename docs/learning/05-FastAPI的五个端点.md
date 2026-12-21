# 05 FastAPI 的五个端点

`server/main.py` 一共不到 300 行（算上注释）。五个接口，两个依赖（`fastapi` + `uvicorn`），数据库是 Python 自带的 `sqlite3`。

这一篇讲三件事：**接口怎么设计**、**校验放哪里**、**为什么有些配置不能省**。

## 一、先看全部接口

| 方法 | 路径 | 干什么 | 状态码 |
|---|---|---|---|
| GET | `/health` | 探活 | 200 |
| POST | `/api/code` | 生成同步码 | 201 |
| GET | `/api/moods/{code}` | 拉全部记录 | 200 / 404 |
| PUT | `/api/moods/{code}` | 写某一天 | 200 / 404 / 422 |
| DELETE | `/api/moods/{code}` | 清空记录 | 200 / 404 |

就这五个。没有注册、没有登录、没有 token。

`{code}` 就是凭证——一个 8 位的串，谁有谁就能读写。这是刻意的：**没有账号系统，就没有"找回密码""注销账号""数据导出"这一整串合规义务**。

## 二、为什么是 PUT 不是 POST

```python
@app.put("/api/moods/{code}")
def put_mood(code: str, body: MoodIn, request: Request):
```

写记录用的是 PUT。原因是语义：

- **PUT** = "把这个资源放到这个位置上"。同一个请求发十次，结果一样（**幂等**）。
- **POST** = "新增一条"。发十次就是十条。

这里"位置"就是 `(code, day)` 这个坐标。今天的心情是唯一的，重复写就是覆盖。所以 PUT 才对。

这个区别不只是"教科书讲究"。它直接决定了**网络重试是否安全**：手机信号不好时，浏览器可能会重发请求。用 PUT，重发无害；用 POST，重发就会多出一条脏数据。

> 一条简单的判断法：**"同一个请求重复发，结果会不会变？"** 不会变（覆盖式写入）→ PUT；会变（追加式写入）→ POST。

## 三、校验交给 Pydantic，别手写 if

```python
class MoodIn(BaseModel):
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    tone: Literal["tired", "wronged", "praise"]
```

这两行就是全部的输入校验。但它做到的事，手写 if 要写七八行：

- `day` 必须是一个符合 `YYYY-MM-DD` 的字符串
- `tone` 只能是三个值之一
- 缺字段、类型不对 → 自动 422

更重要的是：**校验失败时 FastAPI 会返回一个带详细说明的 422**，告诉你哪个字段、期望什么、收到了什么。手写 if 只能返回一句"参数错误"。

### 为什么非校验不可

因为它挡的是"前端被绕过"。

用户可以打开 DevTools，直接：

```js
fetch('https://api.xxx/api/moods/ABCD-EFGH', {
  method: 'PUT',
  body: JSON.stringify({ day: '2026-12-18', tone: '<script>alert(1)</script>' })
});
```

如果不校验，这个 `tone` 就进库了。以后某天有人写了个"把所有历史情绪导出"的功能，这个字符串可能就被渲染出来——一次存储型 XSS。

**所有来自客户端的数据都不可信。** 这不取决于"我的用户都很善良"，而取决于"我的前端可以被任何人改"。

## 四、CORS：为什么必须显式列 PUT

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins(),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
```

页面在 `vcnij0rm70n7.doubao.link`，接口在另一个域名。浏览器的同源策略默认禁止这种跨域请求。

这里有个真实踩过的坑：**`allow_methods` 少写一个 PUT，症状极其诡异**——

- 生成码（POST）成功
- 拉记录（GET）成功
- 写记录（PUT）失败

而且失败得很隐蔽：浏览器会先发一个 `OPTIONS` 预检请求，服务器回 200，但回应的 `Access-Control-Allow-Methods` 里没有 PUT，浏览器就拒绝发真正的请求。控制台报的是 CORS 错误，看起来像"配置全错"，其实只差一个词。

> 所以"列表式配置"一定要**全部列出来，别用 `["*"]` 图省事**。原因是带认证的请求里 `*` 不被接受，而且显式列出会让你在加新方法时被迫想一遍。

### `allow_origins` 默认 `*` 的风险

```python
def allow_origins() -> list[str]:
    raw = os.getenv("ALLOW_ORIGINS", "*")
    return [o.strip() for o in raw.split(",") if o.strip()]
```

开发时默认 `*` 方便，但**上线必须改成具体域名**。

留 `*` 意味着任何网站都能拿用户的浏览器去调这个接口。这个后端没什么可偷的（只有"哪天心情不好"），但如果哪天加了"读取其他码"之类的功能，`*` 就是漏洞。

习惯要在小项目里立住——因为大项目里的坏习惯都是从小项目带过去的。

## 五、201 而不是 200

```python
@app.post("/api/code", status_code=201)
def create_code(request: Request):
```

`201 Created` 的意思是"这个请求确实新建了一个资源"。用 200 也不算错，但 201 更准确，而且让监控和日志能正确分类（"今天创建了多少个码"直接数 201 就行）。

同理：
- `404` = 码不存在（不是"没权限"）
- `422` = 请求体不合法
- `429` = 太频繁了

### 为什么"码不存在"要返回 404 而不是 403

403 的意思是"我知道你是谁，但你不能看"。404 是"这东西不存在"。

如果用 403，攻击者就能通过"403 还是 404"来判断某个码是否存在——这叫**枚举**。返回 404 让他无法区分"码不存在"和"码存在但你没权限"（因为这里也没有"权限"这个概念）。

在只有"有码/没码"两种状态的设计里，统一 404 是正确做法。

## 六、限流：够用就行的版本

```python
def rate_limit(key: str, limit: int = 60, window: int = 60) -> None:
    now = time.time()
    arr = [t for t in _hits[key] if now - t < window]
    if len(arr) >= limit:
        raise HTTPException(status_code=429, detail="too many requests")
    arr.append(now)
    _hits[key] = arr
```

每个 key 存一个时间戳列表。每次请求先把窗口外的旧记录过滤掉，再看剩下几个。

不同接口给了不同额度：

| 接口 | 限额 | 理由 |
|---|---|---|
| 建码 | 20 / 分钟 | 正常用户不会连建 20 个码 |
| 读 | 120 / 分钟 | 合并时可能连发几十条 |
| 写 | 120 / 分钟 | 同上 |
| 清空 | 10 / 分钟 | 这是危险操作，卡紧一点 |

### 这个实现的局限（必须写清楚）

1. **存在进程内存里**，重启就清空
2. **多进程时各算各的**（`uvicorn --workers 4` 实际是 4 倍额度）
3. **多实例部署完全失效**
4. **用 IP 做 key**，同一出口 NAT 后面的一群人会被算成一个人（公司网络、校园网就是这样）

这个项目是单进程单实例，所以够用。

**但如果哪天要扩容，必须把限流挪到网关层**（Nginx/Caddy）或者用 Redis 做共享计数。代码里没做，是因为现在不需要——这属于"知道上限在哪，等到了再说"，而不是"没想到"。

## 七、`client_ip`：反代后面必须读 header

```python
def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
```

部署在 Caddy/Nginx 后面时，`request.client.host` 拿到的是**反代的内网 IP**（通常是 `127.0.0.1`）。所有人的 IP 都一样，限流就彻底失效了。

真实 IP 在 `X-Forwarded-For` 里，格式是 `客户端, 代理1, 代理2`，取第一个。

**但要注意**：这个头是**客户端可以伪造的**。如果你没在前面挂反代，用户随便写个 `X-Forwarded-For: 1.2.3.4` 就能绕过限流。

所以正确的用法是：只在"确信前面一定有反代"时才信任它。这个项目部署在带反代的平台上，所以是安全的。

## 八、为什么模块导入就建表

```python
init_db()      # 在模块级别，不在 startup 事件里
```

FastAPI 有 `@app.on_event("startup")`，正常做法是把建表放那儿。这里没有，因为**测试会重新导入这个模块**（见第 07 篇）：

```python
sys.modules.pop("main", None)
main = importlib.import_module("main")
main.init_db()
```

如果建表在 startup 事件里，重新导入模块并不会触发 startup，测试就得手动调。放在模块级，"导入即完成初始化"，测试和生产的路径就统一了。

代价是：**导入这个模块会有副作用**（创建文件）。这在一般库里是不好的实践，但在"应用的入口文件"里是可以接受的——`main.py` 就是用来当入口的。

## 九、没有的东西，也是设计

这个后端**没有**：

- ORM（SQLAlchemy）
- 用户认证
- 日志系统
- 配置文件
- 缓存
- 异步数据库驱动

每一样都是"如果规模上去就必须加"的东西。现在不加，是因为：

> 这张表一共两个、字段加起来不到十个。用 ORM 是给自己加一层要学的东西。

**技术选型的正确姿势不是"用最好的"，是"用现在这个量级最合适的"。** 而"现在这个量级"要靠自己判断，不能照抄大厂架构。

判断错了怎么办？换。SQLite 换 Postgres，`sqlite3` 换 SQLAlchemy，代码量不大，一两天能改完。这就是"先简单后复杂"能成立的原因——**简单的代码改起来也简单**。

## 可以自己动手验证的地方

1. **看自动生成的接口文档**：跑起后端，打开 `http://127.0.0.1:8010/docs`。FastAPI 会从类型注解自动生成可交互的文档，连 Pydantic 的校验规则都写在里面。这是 FastAPI 最大的实惠。

2. **试校验**：在 `/docs` 里调 `PUT /api/moods/{code}`，把 `day` 填成 `12/18/2026`，看返回的 422 长什么样。

3. **试 CORS**：把 `allow_methods` 里的 `"PUT"` 删掉，重启，然后在页面上试"留下心情"。看控制台报什么错。

4. **试探活**：`curl http://127.0.0.1:8010/health`。这就是部署脚本每天在做的事。

## 一句话总结

这五个接口的设计里，真正值得记的不是 FastAPI 的语法，是三个判断：**PUT 换来了重试安全**、**Pydantic 挡住了绕过前端的请求**、**404 换来了不可枚举**。这三个都不是"框架教的"，是"想清楚了这个接口会被怎么用、被怎么滥用"之后才写对的。