# idol-tweet-bili-sync

偶像 X/Twitter 推文翻译、风控、排队与 Bilibili 动态发布助手。

本项目监控配置的 X/Twitter 公开账号，抓取新推文，翻译为中文，生成适合 Bilibili 动态的纯文本文案，并根据风险评分决定进入延迟发布队列、人工审核队列或阻止队列。

## 作者与贡献

- [shirayuki1145141919801-max](https://github.com/shirayuki1145141919801-max) 发起并维护项目。
- [ChatGPT（Codex）](https://github.com/codex) 参与开发、测试和文档整理。

## 功能列表

- 多偶像 X/Twitter 用户名配置
- Twikit 抓取公开推文
- 推文去重
- 默认跳过转推、回复、引用推、空文本和只有链接的内容
- OpenAI 翻译，未配置 API key 时使用原文占位并标记不确定
- 生成包含译文、原文、来源和原链接的 Bilibili 动态文案
- 风险评分与 `queued` / `needs_review` / `blocked` 状态流
- 默认关闭自动发布
- Playwright 保存 Bilibili 登录态，不保存账号密码
- Playwright 发布纯文本动态
- 遇到验证码、登录失效、敏感词、风控提示时停止发布并截图
- SQLite 保存推文、发布任务、失败原因和截图路径
- FastAPI + Jinja2 极简管理后台
- CLI 脚本支持初始化、添加偶像、同步、发布、登录和测试发布
- 独立的 YouTube 翻唱监控与 B 站视频投稿队列，完整原简介、真实链接、固定标签和「翻唱」合集；见 [YOUTUBE_SETUP.md](YOUTUBE_SETUP.md)
- YouTube 连续读取失败时通过 QQ 机器人发送私聊告警，支持多个收件人

## 安全边界

1. 不建议使用个人主号抓取 X/Twitter。
2. 不建议使用个人主号测试 Bilibili 自动发布。
3. 本项目不绕过验证码。
4. 本项目不保证绕过平台风控。
5. 视频投稿由独立开关控制，不与 X 动态发布混用。
6. 默认关闭自动发布。
7. 用户需要自行承担平台规则风险。

项目通过 Bilibili 网页操作发布，不会逆向私有投稿接口，不会识别或绕过验证码，不会隐藏原文链接，不会伪原创，不会无限重试。上传结果无法确认时暂停视频自动投稿，人工核对稿件后再继续。

## 安装方法

建议 Python 3.11+。

```bash
pip install -r requirements.txt
playwright install chromium
```

复制环境变量：

```bash
cp .env.example .env
```

Windows PowerShell 可使用：

```powershell
Copy-Item .env.example .env
```

### Docker

已发布的容器镜像适用于 Linux x86-64，内置 Chromium、FFmpeg 和 Node.js。将本仓库的 `.env.production.example` 复制成 `.env`，设置自己的 `ADMIN_PASSWORD`，再启动服务。

```bash
docker run -d --name idol-tweet-bili-sync --restart unless-stopped \
  --init --shm-size=512m --env-file .env \
  -p 127.0.0.1:8000:8000 \
  -v idol-sync-data:/app/data \
  -v idol-sync-storage:/app/storage \
  -v idol-sync-screenshots:/app/screenshots \
  ghcr.io/shirayuki1145141919801-max/idol-tweet-bili-sync:0.1.0
```

管理后台在 `http://127.0.0.1:8000`。三个命名卷分别保存 SQLite 数据库、登录态和下载文件、截图。需要在有图形界面的电脑上生成的登录态，可通过 `docker cp` 复制到容器的 `/app/storage`，并确保容器内的 `node` 用户可读。YouTube Cookies 的路径可以设为 `/app/storage/youtube-cookies.txt`，详见 [YOUTUBE_SETUP.md](YOUTUBE_SETUP.md)。

## 环境变量说明

关键配置在 `.env`：

- `DATABASE_URL`：默认 `sqlite:///./data/app.db`
- `X_SOURCE_PROVIDER`：第一版默认 `twikit`
- `X_USERNAME` / `X_EMAIL` / `X_PASSWORD`：Twikit 登录用，建议只读小号
- `X_COOKIES_PATH`：X 登录态保存路径，默认 `./storage/x-cookies.json`
- `TRANSLATION_PROVIDER`：默认 `openai`
- `TRANSLATION_ENABLED`：是否同步后自动翻译；只想抓取原文时设为 `false`
- `OPENAI_API_KEY`：未配置时翻译服务返回原文占位并标记不确定
- `OPENAI_BASE_URL`：OpenAI-compatible 接口地址；DeepSeek 可填 `https://api.deepseek.com`
- `OPENAI_MODEL`：OpenAI 可用 `gpt-4.1-mini`，DeepSeek 可用 `deepseek-v4-flash` 或 `deepseek-v4-pro`
- `BILI_STORAGE_STATE_PATH`：Bilibili 登录态，默认 `./storage/bili-auth.json`
- `AUTO_PUBLISH_ENABLED`：默认 `false`
- `MAX_AUTO_POSTS_PER_DAY`：每日自动发布上限，默认 `5`
- `AUTO_PUBLISH_RISK_THRESHOLD`：自动发布风险阈值，默认 `30`

`.gitignore` 已忽略 `.env`、`data/*.db`、`storage/*`、`screenshots/*`。不要提交 Cookie、Token、密码或 storage state。

## 初始化数据库

```bash
python scripts/init_db.py
```

成功后会创建：

```txt
data/app.db
```

## 运行测试

```bash
python -m unittest discover -s tests
```

## 添加偶像账号

```bash
python scripts/add_idol.py --name "偶像名" --x-username "x_username"
```

禁用添加：

```bash
python scripts/add_idol.py --name "偶像名" --x-username "x_username" --disabled
```

## 配置 Twikit 登录

在 `.env` 中配置：

```env
X_USERNAME=
X_EMAIL=
X_PASSWORD=
X_COOKIES_PATH=./storage/x-cookies.json
```

第一次抓取会尝试登录并保存 cookies。后续优先读取 cookies。遇到验证码、验证挑战或登录失败会停止抓取并输出明确错误；项目不会尝试绕过验证。

## Bilibili 登录态保存

```bash
python scripts/bili_login.py
```

脚本会打开 Chromium。请手动扫码登录 Bilibili，登录完成后回到终端按 Enter，登录态会保存到：

```txt
storage/bili-auth.json
```

项目不保存 Bilibili 账号密码，不在日志中输出 storage state。

## 手动同步

```bash
python scripts/sync_once.py
```

同步流程：

```txt
读取启用 idol
抓取最近推文
去重与过滤
保存 Tweet
翻译
生成 Bilibili 文案
风险评分
创建 PublishJob
```

## 手动发布

自动发布默认关闭。要让 `scripts/publish_once.py` 发布 due job，需要在 `.env` 或后台设置中开启：

```env
AUTO_PUBLISH_ENABLED=true
```

或访问 `/settings` 开启。

```bash
python scripts/publish_once.py
```

发布前会检查：

```txt
AUTO_PUBLISH_ENABLED=true
PublishJob.status=queued
PublishJob.scheduled_at <= now
PublishJob.retry_count < MAX_RETRY_COUNT
PublishJob.risk_score <= AUTO_PUBLISH_RISK_THRESHOLD
当天 published 数量 < MAX_AUTO_POSTS_PER_DAY
```

## 测试 Bilibili 发布

```bash
python scripts/test_bili_publish.py
```

这会直接调用 Playwright 发布一条纯文本测试动态。失败时会返回失败原因和截图路径。

## 启动服务

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

健康检查：

```txt
http://127.0.0.1:8000/health
```

应返回：

```json
{"ok": true}
```

管理后台：

```txt
http://127.0.0.1:8000
```

云端部署请参考 [DEPLOY.md](DEPLOY.md)。部署到公网服务器时建议保持服务监听 `127.0.0.1`，通过 SSH 隧道访问后台，并设置：

```env
ADMIN_AUTH_ENABLED=true
ADMIN_USERNAME=admin
ADMIN_PASSWORD=换成很长的随机密码
X_PLAYWRIGHT_HEADLESS=true
BILI_HEADLESS=true
```

## 管理后台说明

- `/`：系统状态、手动同步、手动发布
- `/idols`：查看、添加、启用/禁用、删除偶像账号
- `/tweets`：查看原文、译文、状态和原推文链接
- `/publish-jobs`：查看文案、风险、状态、失败原因、截图路径，支持放行、阻止、重试
- `/settings`：自动发布开关、发布延迟、每日上限、风险阈值、媒体/引用/回复/转推开关

## JSON API

- `GET /api/idols`
- `POST /api/idols`
- `PATCH /api/idols/{idol_id}`
- `DELETE /api/idols/{idol_id}`
- `GET /api/tweets`
- `GET /api/tweets/{tweet_id}`
- `GET /api/publish-jobs`
- `GET /api/publish-jobs/{job_id}`
- `POST /api/publish-jobs/{job_id}/approve`
- `POST /api/publish-jobs/{job_id}/block`
- `POST /api/publish-jobs/{job_id}/retry`
- `GET /api/settings`
- `PATCH /api/settings`
- `POST /api/sync-once`
- `POST /api/publish-once`

## 常见问题

### 没有配置 OpenAI API key 会怎样？

翻译服务会返回原文占位，`translation_uncertain=true`，风险分增加，通常进入人工审核。

### 为什么普通推文没有自动发布？

检查 `/settings` 或 `.env` 中 `AUTO_PUBLISH_ENABLED` 是否开启；检查任务是否为 `queued`、是否到达 `scheduled_at`、风险分是否超过阈值、每日发布数是否达到上限。

### Bilibili 发布失败怎么办？

查看 `/publish-jobs` 中的 `fail_reason` 和 `screenshot_path`。如果提示登录失效，重新运行：

```bash
python scripts/bili_login.py
```

如果提示验证码、风控或操作频繁，项目会暂停自动发布，请人工处理，不要高频重试。

### Twikit 抓取失败怎么办？

确认 `.env` 的 X 登录配置，或者删除旧 cookies 后重新登录。若平台要求验证，请手动处理或暂停抓取；项目不会绕过验证。

## 推荐默认运行流程

```bash
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
python scripts/init_db.py
python scripts/add_idol.py --name "偶像名" --x-username "x_username"
python scripts/bili_login.py
python scripts/sync_once.py
python scripts/test_bili_publish.py
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 风险提示

X/Twitter 和 Bilibili 的页面结构、风控策略和平台规则可能变化。自动化发布存在账号限制、登录失效、验证码、敏感词拦截和平台处罚风险。请控制频率，使用专门账号测试，默认保持自动发布关闭，并在确认流程可靠后再谨慎开启。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。
