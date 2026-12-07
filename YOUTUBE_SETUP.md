# YouTube 翻唱视频搬运

在 `.env` 中用 `YOUTUBE_CHANNEL_ID`、`YOUTUBE_CREATOR_NAME` 和 `YOUTUBE_COLLECTION_NAME` 配置频道、创作者名和 B 站合集。环境变量模板使用公开频道作为示例。

这是 B 站视频投稿功能，与现有的 X 动态发布分开。首次启用时保存 UTC 起始时间，只处理此后公开的新翻唱；不会自动补搬历史视频。两个开关默认关闭。不会修改现有 `.env`、X 登录态、B 站登录态或历史推文数据。

## 投稿规则

- 标题使用 `【创作者名】歌曲名` 格式，封面使用 YouTube 原缩略图，分区「音乐」。
- 仅接受标题明确标注 `歌ってみた`、`cover/covered` 或 `翻唱` 的视频；排除歌枠、歌回、直播和直播回放。歌曲名有歧义时进入人工确认。
- 三个标签分别是 `COVER`、歌曲名和创作者名。
- 简介保留 YouTube 原语言和完整内容，不翻译，不复制网页折叠的简介预览；读取真实链接目标并还原 YouTube 重定向链接。转载来源单独填入原 YouTube 视频 URL。
- 必须选中配置的 B 站合集。合集缺失或同名不唯一时停止投稿。
- B 站简介最多 2000 字，标题最多 80 字，单个标签最多 20 字。超出限制或链接仍不完整时保留原文，进入 `needs_review`，不会自动截断。
- 正常新任务延迟 20 分钟，按时间逐个投稿；与 X 动态共用 B 站操作锁，避免同时操作。
- 按 YouTube 视频 ID 持久化去重，提交成功记为 `submitted`（不等于 B 站审核已通过）。未确认结果记为 `unknown`，暂停视频自动投稿，不自动重试。
- 提交前失败记为 `failed`，暂停视频自动投稿。X 动态的自动发布开关不受影响。
- 默认下载不超过 1080p 的 H.264 MP4 和音轨，用 ffmpeg 合并，ffprobe 确认音轨、画面、有效时长。单个视频上限 1GB；上传超时默认 30 分钟。确认提交并入库后删除 MP4 缓存，保留封面、截图和记录。`YOUTUBE_KEEP_DOWNLOADS=true` 可保留视频缓存。

## 本地预览（不入库、不下载、不投稿）

先替换示例里的 `VIDEO_ID`，再在项目目录运行。

```bash
python scripts/youtube.py preview https://www.youtube.com/watch?v=VIDEO_ID
```

## 在服务器上启用

1. 按 [云端部署指南](DEPLOY.md) 安装服务，再安装提供 `ffmpeg` 和 `ffprobe` 的 `ffmpeg` 系统包。服务需要能访问 YouTube、Google 视频 CDN 和 B 站。
2. 配置频道和合集，用服务账号运行预览。需要登录时，用 `YOUTUBE_COOKIES_PATH` 指向自己账号的 Netscape 格式 Cookies 文件，并将文件权限设为 `600`。将 yt-dlp 支持的 Node.js 或 Deno 加入服务进程的 `PATH`。要使用独立的 yt-dlp 可执行文件，可以设置 `YOUTUBE_YTDLP_BINARY`。
3. 用服务账号执行 `python scripts/youtube.py enable` 建立历史基线并启用监控。历史翻唱应标为 `baseline`，直播及其他内容应标为 `skipped`。
4. 确认基线、视频下载和投稿字段后，用 `python scripts/youtube.py auto-on` 开启自动投稿。只同步有权重新发布的内容。

## 管理与暂停

管理后台增加 `/youtube` 页面，可以开启/暂停视频监控和自动投稿、查看完整简介、修正歌曲名后重新入队。首次启用时间在页面显示为 UTC。

```bash
sudo -u idolbot -H .venv/bin/python scripts/youtube.py status
sudo -u idolbot -H .venv/bin/python scripts/youtube.py scan
sudo -u idolbot -H .venv/bin/python scripts/youtube.py auto-off
```

`auto-off` 暂停接下来的视频投稿，不取消已经发出的提交请求。`disable` 同时暂停 YouTube 扫描。不会关闭 X 动态。

投稿前会再次读取开关，上传过程中暂停也会阻止最后的投稿点击。已经点击投稿的请求仍需在 B 站核对。

服务重启会把遗留的 `uploading` 转为 `unknown`，并暂停视频自动投稿。发生 `unknown` 时，先在 B 站创作中心的稿件管理核对。若已提交，在 `/youtube` 页面记录 BV 链接；若确认没有提交成功，勾选确认无稿件，再检查并重新入队。正在上传的任务不能直接修改状态。服务使用单进程运行；不要在运行中的服务外同时执行 `publish-once`，或启动第二个服务进程。

YouTube Atom feed 只提供最近约 15 项。正常每 10 分钟轮询可以及时发现；若服务离线太久、频道在此期间上传超过 feed 范围，不能保证发现已离开 feed 的视频。已发现但尚未公开或暂时读取失败的视频会继续检查。未明确标注为翻唱的视频不会由模型猜测后自动投稿。

## QQ 读取失败告警

可使用 QQ 开放平台的机器人，在 YouTube 订阅源或视频详情连续 3 轮读取失败时给收件人发私聊。每位收件人在同一次故障中收到一条，读取恢复后重新计数。

1. 在 QQ 开放平台创建机器人，并用收件账号添加机器人为好友、允许接收主动消息。
2. 在本机安装 `websockets`，运行 `python scripts/bind_qq_alert.py`，按提示完成收件人绑定和试发。脚本将配置保存到本机的 `storage/qq-alert.env`。
3. 将文件里的 `QQ_BOT_APP_ID`、`QQ_BOT_CLIENT_SECRET` 和 `QQ_NOTIFY_OPENID` 配置到部署环境的 `.env`，设置 `NOTIFY_PROVIDER=qq`，重启服务。追加收件人可运行 `python scripts/bind_qq_alert.py --add-recipient`，将新 OpenID 以逗号分隔加入 `QQ_NOTIFY_ADDITIONAL_OPENIDS`。把机器人密钥和收件 OpenID 保存在私有配置中。
