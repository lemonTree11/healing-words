# 心情记录后端

配合「留一句给你」手绘版页面的同步服务。只存「哪天 + 哪种情绪」，不存任何文字，不收集手机号。

## 本地跑起来

```powershell
cd server
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```

打开 http://127.0.0.1:8000/docs ，可以直接点着测每一个接口。

> 本机 8000 若被别的项目占着（比如 CaseHub），改用 `--port 8010` 起服务，同时把页面的 `API_BASE` 一起改成 `http://127.0.0.1:8010`。

## 前端怎么连上它

页面脚本顶部按这个顺序决定后端地址（完整注释在 `healing-warm.html` 里）：

```js
const API_BASE = API_PARAM                                  // 1. 链接带 ?api=... 就用它
  ? API_PARAM.trim().replace(/\/+$/, '')
  : ((location.hostname === 'localhost' || location.hostname === '127.0.0.1')
      ? 'http://127.0.0.1:8010'                            // 2. 本地打开 → 本机 8010
      : (location.protocol === 'http:' || location.protocol === 'https:')
          ? location.origin                                // 3. 线上 http(s) → 同域
          : '');                                           // 4. file:// → 没有后端
```

所以：

- **本地双击打开**（`file://`）→ 没有后端，同步入口显示「记录只存在这台设备上」，这是对的
- **同域部署**（下面那种）→ 自动用当前域名，链接后面什么都不用挂
- **页面托管在别处、只有后端在这里** → 用 `页面地址?api=https://你的后端域名`，同时把
  `ALLOW_ORIGINS` 配上页面那个域名，否则浏览器会拦

页面走 https，后端也必须 https，否则混合内容会被浏览器直接拦掉 —— 同域部署自动满足这一条。

## 跑测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/code` | 新建同步码，返回 `{"code":"K7FQ-2M9X"}` |
| GET | `/api/moods/{code}` | 拉全部记录 |
| PUT | `/api/moods/{code}` | 写某天，body `{"day":"2026-12-18","tone":"tired"}` |
| DELETE | `/api/moods/{code}` | 清空该码所有记录 |

`tone` 只接受 `tired` / `wronged` / `praise`。

读回来的结构：

```json
{"days": {"2026-12-18": {"tone": "tired", "at": "2026-12-18T07:12:00+00:00"}}}
```

带 `at` 是为了前端跨设备合并时能判断哪边更新。

## 部署

同域部署：页面和接口共用一个域名，Caddy 把 `/api/*` 转给后端，其余静态文件直接发。

```
https://你的域名/          → healing-warm.html（挂成 index.html）
https://你的域名/api/...   → FastAPI
```

这样部署的好处是页面里不用写死后端地址：页面判断自己是 http(s) 打开的，
就用 `location.origin` 当 API 地址，同域下天然正确。没有跨域，也没有混合内容。

四步：

1. 域名 A 记录指向这台服务器；安全组放行 80 / 443（Caddy 要这两个端口签证书）
2. `copy .env.example .env`（macOS/Linux 用 `cp`），把 `SITE_DOMAIN` 改成你的域名
3. `docker compose up -d`
4. 浏览器打开 `https://你的域名/`，同步入口应该显示「跨设备同步」，不是「只存这台设备」

证书 Caddy 自动申请、自动续期；数据落在 `./data/heal.db`，**备份这一个文件就是备份全部数据**（`.db-wal` 和 `.db-shm` 是 WAL 模式的临时文件，停服务后一起拷更稳妥）。

换域名只改 `.env` 再 `docker compose up -d`，不用碰 `Caddyfile`。

### 为什么不让页面和接口分在两个域名

如果页面在 A 域名、接口在 B 域名，就要同时处理两件事：CORS 白名单（漏配一个方法就出
"生成码成功、记录同步不过去"这种怪事），以及 https 页面调 http 接口被浏览器拦掉。
同域之后这两个问题都不存在。`?api=` 参数仍然可用，留给"页面托管在别处、只有后端在这里"的情况。

### 本地起两个容器试部署

```powershell
cd server
$env:SITE_DOMAIN = "localhost"   # 不设也行，默认就是 localhost
docker compose up --build
```

打开 https://localhost —— 证书是本机自签的，浏览器会提示不安全，点继续即可。

## 几个必须知道的事

- **同步码就是密码**。泄露等于记录泄露。现在码是 8 位（约 40 位熵），够用，但别在公开地方贴出来。
- **限流是单进程内存版**，只挡随手枚举。多实例部署要换到网关层（Caddy 或 Nginx）。
- **CORS 别长期留 `*`**，上线时写成具体域名（同域部署时它其实用不到，但留着是对的）。
- **不要加心情分析、情绪报告**这类功能，容易滑向医疗建议，那是另一套责任。
- 用户要能一键清空，`DELETE` 已经提供了，前端记得给入口。
