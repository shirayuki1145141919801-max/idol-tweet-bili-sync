"""YouTube monitoring commands. Preview never creates a DB or uploads anything."""
import argparse
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.config import settings
from app.sources.youtube_provider import VIDEO_ID, YouTubeProvider
from app.services.youtube_service import make_submission


def main():
    parser = argparse.ArgumentParser(description="YouTube 翻唱监控、预览和投稿队列")
    sub = parser.add_subparsers(dest="command", required=True)
    preview = sub.add_parser("preview", help="联网读取完整简介和投稿字段，不下载、不入库、不投稿")
    preview.add_argument("url")
    for name, help_text in {
        "enable": "建立启用时间并扫描；只搬以后的新翻唱，不开启自动投稿",
        "scan": "立即扫描并入库，不执行投稿",
        "status": "查看开关与视频队列",
        "auto-on": "开启视频自动投稿，会实际提交到 B 站",
        "auto-off": "暂停视频自动投稿",
        "disable": "暂停 YouTube 监控和视频自动投稿",
        "publish-once": "按开关设置处理一个到期的视频投稿",
    }.items():
        sub.add_parser(name, help=help_text)
    args = parser.parse_args()
    if args.command == "preview":
        parts = urlsplit(args.url)
        if parts.hostname in {"youtube.com", "www.youtube.com"} and parts.path == "/watch":
            video_id = parse_qs(parts.query).get("v", [""])[0]
        elif parts.hostname == "youtu.be":
            video_id = parts.path.strip("/")
        else:
            parser.error("请输入 YouTube watch 或 youtu.be 视频链接")
        if not VIDEO_ID.fullmatch(video_id):
            parser.error("视频 ID 格式错误")
        metadata = YouTubeProvider().metadata(video_id)
        fields, reason = make_submission(metadata)
        print(json.dumps({"source_url": metadata.source_url, "source_title": metadata.title,
                          "live_status": metadata.live_status, "collection": settings.youtube_collection_name,
                          **fields, "review_reason": reason}, ensure_ascii=False, indent=2))
        return

    from sqlmodel import Session, select
    from app.core.logger import setup_logging
    from app.db.init_db import init_db
    from app.db.models import YouTubeMonitor, YouTubeVideo
    from app.db.session import engine
    from app.services.settings_service import SettingsService
    from app.services.youtube_service import YouTubeService

    setup_logging()
    init_db()
    with Session(engine) as session:
        config = SettingsService(session)
        if args.command == "enable":
            if session.get(YouTubeMonitor, settings.youtube_channel_id) is None:
                session.add(YouTubeMonitor(channel_id=settings.youtube_channel_id))
                session.commit()
            config.set("youtube_enabled", "true")
            print("监控已开启，首次启用前的视频不会投稿。")
            print("本次入队：", asyncio.run(YouTubeService(session).sync()))
        elif args.command == "scan":
            print("本次入队：", asyncio.run(YouTubeService(session).sync()))
        elif args.command == "auto-on":
            if not config.get_bool("youtube_enabled", settings.youtube_enabled) or session.get(YouTubeMonitor, settings.youtube_channel_id) is None:
                parser.error("请先执行 enable 建立启用时间并扫描，之后再开启自动投稿")
            uncertain = session.exec(select(YouTubeVideo).where(YouTubeVideo.status.in_(["uploading", "unknown"]))).first()
            if uncertain:
                parser.error("有未确认的稿件，请先在 B 站稿件管理确认，并在视频后台记录结果")
            config.set("youtube_auto_publish_enabled", "true")
            print("视频自动投稿已开启；现有 queued 任务到期后会实际投稿。")
        elif args.command in {"auto-off", "disable"}:
            config.set("youtube_auto_publish_enabled", "false")
            if args.command == "disable":
                config.set("youtube_enabled", "false")
            print("YouTube 自动投稿已暂停。已发出的提交请求需要在 B 站确认结果。")
        elif args.command == "publish-once":
            print("本次提交：", asyncio.run(YouTubeService(session).publish_one()))
        else:
            print("监控：", config.get_bool("youtube_enabled", settings.youtube_enabled))
            print("自动投稿：", config.get_bool("youtube_auto_publish_enabled", settings.youtube_auto_publish_enabled))
            monitor = session.get(YouTubeMonitor, settings.youtube_channel_id)
            print("启用时间(UTC)：", monitor.started_at if monitor else "未启用")
            videos = session.exec(select(YouTubeVideo).order_by(YouTubeVideo.created_at.desc()).limit(50)).all()
            for video in videos:
                print(video.video_id, video.status, video.title or video.source_title, video.fail_reason or "", video.bili_url or "")


if __name__ == "__main__":
    main()
