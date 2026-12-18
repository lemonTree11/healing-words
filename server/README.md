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

页面脚本顶部有这么一段：

```js
const API_BASE = (location.hostname === 'localhost' || location.hostname === '127.0.0.1')
  ? 'http://127.0.0.1:8010'
  : '';
```

线上那份末尾是空字符串，所以同步入口只会显示「记录只存在这台设备上」。把 server 部署好、拿到域名之后，把那个空字符串换成 `https://api.你的域名` 再发布一次页面，同步才真正接通。

页面走 https，后端也必须 https，否则浏览器会因为混合内容直接拦掉请求。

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

1. 把 `Caddyfile` 里的 `api.example.com` 换成你的域名，A 记录指向服务器
2. 改 `docker-compose.yml` 里的 `ALLOW_ORIGINS` 为页面实际域名
3. `docker compose up -d`

Caddy 会自动申请 HTTPS 证书。数据落在 `./data/heal.db`，备份这个文件就是备份全部数据。

## 几个必须知道的事

- **同步码就是密码**。泄露等于记录泄露。现在码是 8 位（约 40 位熵），够用，但别在公开地方贴出来。
- **限流是单进程内存版**，只挡随手枚举。多实例部署要换到网关层（Caddy 或 Nginx）。
- **CORS 别长期留 `*`**，上线时写成具体域名。
- **不要加心情分析、情绪报告**这类功能，容易滑向医疗建议，那是另一套责任。
- 用户要能一键清空，`DELETE` 已经提供了，前端记得给入口。
