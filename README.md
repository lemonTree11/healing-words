# 留一句给你

[![tests](https://github.com/lemonTree11/healing-words/actions/workflows/test.yml/badge.svg)](https://github.com/lemonTree11/healing-words/actions/workflows/test.yml)

一个手绘风格的小页面：选一种心情，收下一句写给你自己的话，可以存成图带走。

不是为了增长做的。它解决的是一个很具体的时刻——晚上很累、又说不清累在哪，想有人对自己说句像样的话。所以它不催你注册、不弹窗、不要手机号，进来就是一句话。

<p align="center">
  <img src="docs/screenshots/01-home.png" width="200" alt="选一种心情">
  <img src="docs/screenshots/02-answer.png" width="200" alt="收下一句话">
  <img src="docs/screenshots/03-card.png" width="170" alt="存下来的卡片">
  <img src="docs/screenshots/04-mood.png" width="200" alt="心情记录">
</p>

## 有什么

- **三种心情分流**：我累了 / 有点委屈 / 想被夸一句，每种 10 句，共 30 句。话术是人写的，没有名人名言，没有网络金句。
- **逐字出现**：像有人慢慢写下来，不是整块弹出来。
- **存成图**：3:4 竖版卡片（900×1200），米色纸底、手绘虚线框、手写体，末尾落款「一个陌生人」。手机长按保存，桌面点按钮下载。
- **今天的一句**：按日期挑一句，一天之内不变。不想选的时候也有东西可看。
- **这些天，你来过**：最近 28 天的心情格子，颜色区分情绪，底部按出现最多的那种生成一句总结。
- **同步码**：生成一串 8 位码，在另一台设备输入，记录就跟过去。不用注册，不收集手机号。

## 怎么跑

页面是单个 HTML 文件，双击就能打开，没有任何构建步骤。

```powershell
start healing-warm.html
```

同步功能需要后端，不用的话可以跳过。

```powershell
cd server
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn main:app --port 8010
```

页面在本地打开时会自动连 `127.0.0.1:8010`。想让它连别的地址，链接后面加 `?api=`：

```
healing-warm.html?api=https://api.your-domain.com
```

**线上推荐同域部署**：页面和接口挂同一个域名，Caddy 把 `/api/*` 转给后端。这样链接后面不用挂参数，也不会有跨域和混合内容两个坑。配置已经写好了，在 `server/`：

```powershell
cd server
copy .env.example .env      # 把 SITE_DOMAIN 改成你的域名
docker compose up -d
```

细节（域名解析、证书、备份、换域名）在 [`server/README.md`](server/README.md)。

## 测试

23 个用例：后端 12 个接口测试，页面 11 个端到端测试（选情绪、话术渲染、文字不溢出卡片、存图尺寸、心情格、跨设备同步、错码拒绝、刷新后记录还在）。

```powershell
# 一次性装好测试依赖
.\server\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# 后端接口
.\server\.venv\Scripts\python.exe -m pytest server/test_api.py -q

# 页面（会自己起一个临时后端和静态服务器，不碰你正在跑的服务）
.\server\.venv\Scripts\python.exe -m pytest tests/e2e -q
```

端到端测试用本机 Chrome，不下载额外浏览器。跑一次约 100 秒。

这两组测试在每次 push 到 main 时都会自动跑一遍：`.github/workflows/test.yml`，Python 3.12 和 3.13 各跑一次（3.12 是线上 Docker 用的版本，3.13 是本地开发用的），失败时报告作为 artifact 留七天。徽章就是它。

截图也能重新生成：

```powershell
.\server\.venv\Scripts\python.exe scripts/screenshots.py
```

## 目录

```
healing-warm.html        页面本体，单文件，CSS/JS 全内联
docs/screenshots/        README 里的图
docs/learning/           九篇学习笔记（讲为什么这么写，不是讲语法）
scripts/screenshots.py   重新生成上面那些图
server/                  同步后端（FastAPI + SQLite），同域部署的 Caddy 配置也在这里
tests/e2e/               端到端测试
.github/workflows/       改完自动跑测试
```

## 想读代码，从这里开始

代码里每一处不显然的地方都写了中文注释。如果你想顺着看一遍，`docs/learning/` 里有九篇笔记，**讲的是"为什么这么写"，不是"这里写了什么"**：

| 篇 | 讲什么 |
|---|---|
| [01 单文件页面怎么组织](docs/learning/01-单文件页面怎么组织.md) | 1300 行的 HTML 靠什么不混乱 |
| [02 手绘风是怎么画出来的](docs/learning/02-手绘风是怎么画出来的.md) | 硬阴影、微旋转、双层纸纹 |
| [03 canvas 存图与断行算法](docs/learning/03-canvas存图与断行算法.md) | 一个能复用的中文断行算法 |
| [04 本地优先与跨设备合并](docs/learning/04-本地优先与跨设备合并.md) | 时区坑、离线可用、冲突怎么裁决 |
| [05 FastAPI 的五个端点](docs/learning/05-FastAPI的五个端点.md) | 为什么用 PUT、校验放哪、CORS |
| [06 SQLite 两张表与幂等写入](docs/learning/06-SQLite两张表与幂等写入.md) | 主键为什么是 (user_id, day) |
| [07 pytest 夹具与测试隔离](docs/learning/07-pytest夹具与测试隔离.md) | 测试为什么会互相污染 |
| [08 Playwright 端到端与等待策略](docs/learning/08-Playwright端到端与等待策略.md) | E2E 为什么不稳，怎么稳 |
| [09 部署与工程取舍](docs/learning/09-部署与工程取舍.md) | 所有"没做"的理由 |

## 几个刻意的取舍

**同步码，不做登录。** 登录要验证码、要存手机号、要处理注销，还会让人先付出一次成本才能拿到一句话。同步码是游戏存档密码的思路：一串码就是全部凭证，服务器只存「哪天 + 哪种情绪」，不存任何文字。

**不做留言墙。** 一旦有用户内容，就要做审核、举报、留存日志，是另一个量级的责任。现在没有 UGC，也就没有这些义务。

**不做情绪分析报告。** 那些图看起来很像轻度医疗建议，一旦话术说得像诊断，责任就变了。所以只给格子和一句总结，不做趋势判断。

**存图只给图片，不挂二维码和链接。** 卡片本身是完整的，不需要被拉回某个页面才算有用。

## 已知限制

- **同步码丢了就找不回**。没有邮箱绑定，也就没有找回机制。这是不收集信息的代价。
- **限流是单进程内存版**，只能挡随手枚举。多实例部署要挪到网关层。
- **手写体依赖 CDN**。字体拉不到时会退成楷体/宋体，页面还能用，但没那么好看。
- **没做数据导出**。现在只能清空，不能带走。

## 后面可以做的

- 云端的码支持"合并去重"以外的冲突提示
- 卡片支持换纸色
- 数据导出（现在只能清空，不能带走）

---

话术都写在 `healing-warm.html` 的 `LINES` 里，改几句不用动别的地方。