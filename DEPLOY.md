# 云端部署指南

目标：把 `idol-tweet-bili-sync` 放到 Linux VPS 上长期运行。云端会负责定时抓取、翻译、生成图片卡片、上传原图并发布 Bilibili 动态。

## 服务器建议

- Ubuntu 22.04 或 24.04
- 2 核 CPU
- 2GB 内存起步，4GB 更稳
- 20GB 磁盘以上

不要用静态网站托管。本项目需要 Playwright Chromium、SQLite、持久化 storage 和后台调度器。

## 重要安全原则

1. 不要把 `.env`、`data/app.db`、`storage/` 上传到 GitHub。
2. 云端只监听 `127.0.0.1:8000`，后台通过 SSH 隧道访问。
3. 云端必须设置 `ADMIN_AUTH_ENABLED=true` 和强密码。
4. 本地服务和云端服务不要同时开自动发布，避免重复发动态。
5. X / Bilibili 如果要求验证码或重新登录，项目会停止，不绕过验证。

## 1. 准备服务器

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git rsync
sudo useradd --system --create-home --home-dir /opt/idol-tweet-bili-sync --shell /usr/sbin/nologin idolbot
```

## 2. 上传项目

在本地 Git 仓库导出当前提交并上传。将 `YOUR_SERVER_IP` 换成你的服务器 IP。

```bash
git archive --format=tar.gz --output=idol-tweet-bili-sync.tar.gz HEAD
scp idol-tweet-bili-sync.tar.gz root@YOUR_SERVER_IP:/tmp/
ssh root@YOUR_SERVER_IP 'tar -xzf /tmp/idol-tweet-bili-sync.tar.gz -C /opt/idol-tweet-bili-sync'
```

打包文件只包含当前提交中的文件。环境变量和运行数据按下一步单独传输。

## 3. 上传运行数据

这些文件很敏感，只传到服务器，不提交 Git：

```txt
.env
data/app.db
storage/x-auth.json
storage/bili-auth.json
```

推荐先在本地把 `.env.production.example` 复制成 `.env` 并填好：

```bash
cp .env.production.example .env
```

云端关键配置建议：

```env
APP_ENV=production
APP_HOST=127.0.0.1
APP_PORT=8000
ADMIN_AUTH_ENABLED=true
ADMIN_USERNAME=admin
ADMIN_PASSWORD=换成很长的随机密码
X_SOURCE_PROVIDER=playwright_x
X_PLAYWRIGHT_HEADLESS=true
BILI_HEADLESS=true
AUTO_PUBLISH_ENABLED=false
IMAGE_CARD_PUBLISH_ENABLED=true
ORIGINAL_MEDIA_PUBLISH_ENABLED=true
MAX_AUTO_POSTS_PER_DAY=0
```

第一次确认云端发布流程正常前，建议先保持：

```env
AUTO_PUBLISH_ENABLED=false
```

## 4. 安装 Python 依赖

在服务器上执行：

```bash
cd /opt/idol-tweet-bili-sync
python3 -m venv .venv
. .venv/bin/activate
pip install -U pip
pip install -r requirements.txt
python -m playwright install --with-deps chromium
python scripts/init_db.py
```

设置文件权限：

```bash
sudo chown -R idolbot:idolbot /opt/idol-tweet-bili-sync
sudo chmod 600 /opt/idol-tweet-bili-sync/.env
sudo chmod -R go-rwx /opt/idol-tweet-bili-sync/storage /opt/idol-tweet-bili-sync/data
```

## 5. 手动冒烟测试

先用 service 用户测试：

```bash
sudo -u idolbot -H bash -lc 'cd /opt/idol-tweet-bili-sync && . .venv/bin/activate && X_PLAYWRIGHT_HEADLESS=true python scripts/sync_once.py --limit 1'
```

测试 Bilibili 发布前，请确认你愿意发布测试动态：

```bash
sudo -u idolbot -H bash -lc 'cd /opt/idol-tweet-bili-sync && . .venv/bin/activate && BILI_HEADLESS=true python scripts/test_bili_publish.py'
```

如果 Bilibili 或 X 提示登录失效，需要重新生成登录态。可以在本地重新登录后上传 `storage/x-auth.json` 或 `storage/bili-auth.json`，也可以用带图形界面的方式在服务器上登录。

## 6. 安装 systemd 服务

```bash
sudo cp /opt/idol-tweet-bili-sync/deploy/idol-tweet-bili-sync.service /etc/systemd/system/idol-tweet-bili-sync.service
sudo systemctl daemon-reload
sudo systemctl enable idol-tweet-bili-sync
sudo systemctl start idol-tweet-bili-sync
```

查看日志：

```bash
sudo journalctl -u idol-tweet-bili-sync -f
```

重启服务：

```bash
sudo systemctl restart idol-tweet-bili-sync
```

## 7. 访问后台

服务默认只监听服务器本机的 `127.0.0.1:8000`。在你的电脑上开 SSH 隧道：

```bash
ssh -L 8000:127.0.0.1:8000 root@YOUR_SERVER_IP
```

然后本地浏览器访问：

```txt
http://127.0.0.1:8000
```

浏览器会要求输入后台账号密码，也就是 `.env` 里的：

```env
ADMIN_USERNAME=
ADMIN_PASSWORD=
```

### 手机访问后台

不要直接把服务器的 `8000` 端口开放到公网。手机端推荐用 SSH 隧道访问，方式和电脑一样，只是换成手机 SSH App。

可用 App：

- iOS：Termius
- Android：Termius、JuiceSSH

在 App 里新建主机：

```txt
Host: 服务器公网 IP
Username: ubuntu
Password: 你的服务器 ubuntu 密码
```

然后添加端口转发：

```txt
Type: Local
Local host: 127.0.0.1
Local port: 8000
Destination host: 127.0.0.1
Destination port: 8000
```

保持 SSH 连接不要断开，再用手机浏览器访问：

```txt
http://127.0.0.1:8000
```

浏览器会要求输入后台账号密码，也就是 `.env` 里的 `ADMIN_USERNAME` 和 `ADMIN_PASSWORD`。

## 8. 切换自动发布

确认云端同步、图片生成、Bilibili 发布都正常后，再在后台 `/settings` 开启自动发布，或修改 `.env`：

```env
AUTO_PUBLISH_ENABLED=true
```

修改 `.env` 后需要重启：

```bash
sudo systemctl restart idol-tweet-bili-sync
```

## 常见问题

### 云端后台打不开

先看服务：

```bash
sudo systemctl status idol-tweet-bili-sync
sudo journalctl -u idol-tweet-bili-sync -n 100
```

确认 SSH 隧道还开着：

```bash
ssh -L 8000:127.0.0.1:8000 root@YOUR_SERVER_IP
```

### Playwright 启动失败

重新安装 Chromium 依赖：

```bash
cd /opt/idol-tweet-bili-sync
. .venv/bin/activate
python -m playwright install --with-deps chromium
```

### X 或 Bilibili 登录失效

重新登录并替换对应登录态：

```txt
storage/x-auth.json
storage/bili-auth.json
```

项目不会绕过验证码或风控。

### 重复发布

只保留一处服务开启自动发布。云端启用后，本地不要再开 `uvicorn` 调度器，或者至少把本地 `AUTO_PUBLISH_ENABLED=false`。
