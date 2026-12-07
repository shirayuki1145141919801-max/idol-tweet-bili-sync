import asyncio
import json
import logging
import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import aliased
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.core.config import settings
from app.db.models import YouTubeMonitor, YouTubeVideo, utcnow
from app.services.settings_service import SettingsService
from app.sources.youtube_provider import FeedVideo, VideoMetadata, YouTubeProvider

logger = logging.getLogger(__name__)
COVER_MARKER = re.compile(r"歌ってみた|翻唱|(?<![a-z])cover(?:ed)?(?![a-z])", re.I)
STREAM_MARKER = re.compile(r"歌枠|歌回|耐久|生配信|歌配信|ライブ配信|livestream", re.I)


def song_name(title: str, creator: str) -> str:
    result = re.sub(r"【(?:歌ってみた|翻唱|cover|covered|" + re.escape(creator) + r")】|\[(?:cover|covered|翻唱)\]", "", title, flags=re.I)
    result = re.split(r"\s*(?:[-/|｜]\s*)?\bcover(?:ed)?\s+by\b|\s+\bcover\b(?=\s*[-/|（(]|\s*$)", result, maxsplit=1, flags=re.I)[0]
    result = re.sub(r"(?:[-/|｜]\s*)?" + re.escape(creator) + r"\s*$", "", result).strip(" \t-/|｜　")
    # Removing an optional translated song name can be ambiguous: leave it for review.
    return result


def make_submission(metadata: VideoMetadata) -> tuple[dict, str | None]:
    name = song_name(metadata.title, settings.youtube_creator_name)
    title = f"【{settings.youtube_creator_name}】{name}"
    tags = ["COVER", name, settings.youtube_creator_name]
    description = metadata.description  # Preserve language, whitespace and complete links.
    payload = {"song_name": name, "title": title, "description": description,
               "tags_json": json.dumps(tags, ensure_ascii=False), "thumbnail_url": metadata.thumbnail}
    reason = None
    if not name or name == metadata.title and not COVER_MARKER.search(metadata.title):
        reason = "无法确定歌曲名"
    elif re.search(r"【|】|\bcover(?:ed)?\b|[/|｜]", name, re.I):
        reason = "歌曲名格式不明确，需要人工确认"
    elif len(title) > 80 or any(len(tag) > 20 or "," in tag for tag in tags):
        reason = "标题超过 80 字或标签超过 20 字/含逗号，需要人工处理"
    elif not description or len(description) > 2000:
        reason = "YouTube 简介为空或超过 B 站 2000 字上限，原文已保留"
    elif re.search(r"https?://\S*(?:…|\.\.\.)", description):
        reason = "简介仍有无法还原的缩略链接，原文已保留"
    elif metadata.duration <= 0 or metadata.duration > 1200:
        reason = "视频时长缺失或超过 20 分钟，需要确认是否为单曲翻唱"
    return payload, reason


class YouTubeService:
    def __init__(self, session: Session, provider=None):
        self.session = session
        self.provider = provider or YouTubeProvider()
        self.config = SettingsService(session)
        self.read_failure: str | None = None

    def recover_interrupted_uploads(self) -> int:
        """Run once when the single service process starts, before scheduling jobs."""
        result = self.session.execute(update(YouTubeVideo).where(
            YouTubeVideo.status == "uploading",
        ).values(status="unknown", fail_reason="服务曾在上传中停止，请核对 B 站稿件后记录结果", updated_at=utcnow()))
        self.session.commit()
        if result.rowcount:
            self.config.set("youtube_auto_publish_enabled", "false")
            logger.warning("恢复 %s 条中断的视频任务为 unknown，已暂停视频自动投稿", result.rowcount)
        return result.rowcount

    async def sync(self) -> int:
        self.read_failure = None
        if not self.config.get_bool("youtube_enabled", settings.youtube_enabled):
            return 0
        channel_id = self.provider.channel_id
        try:
            feed = await asyncio.to_thread(self.provider.feed)
        except Exception as exc:
            self.read_failure = f"频道订阅源（{type(exc).__name__}）"
            raise
        monitor = self.session.get(YouTubeMonitor, channel_id)
        first_scan = monitor is None
        if monitor is None:
            monitor = YouTubeMonitor(channel_id=channel_id)
            self.session.add(monitor)
            try:
                self.session.commit()
            except IntegrityError:
                self.session.rollback()
                monitor = self.session.get(YouTubeMonitor, channel_id)
            logger.info("YouTube 基线时间已建立 channel=%s；仅处理此后公开的翻唱", channel_id)
        feed_ids = {entry.video_id for entry in feed}
        pending = self.session.exec(select(YouTubeVideo).where(YouTubeVideo.channel_id == channel_id).where(YouTubeVideo.status.in_(["pending", "upcoming"]))).all()
        feed.extend(FeedVideo(video.video_id, video.source_title, video.published_at or video.created_at)
                    for video in pending if video.video_id not in feed_ids)
        created = 0
        for entry in feed:
            video = self.session.get(YouTubeVideo, entry.video_id)
            if video and video.status not in {"pending", "upcoming"}:
                continue
            if video is None:
                video = YouTubeVideo(video_id=entry.video_id, channel_id=channel_id,
                                     source_url=f"https://www.youtube.com/watch?v={entry.video_id}",
                                     source_title=entry.title, published_at=entry.published_at)
                self.session.add(video)
                try:
                    self.session.commit()
                except IntegrityError:
                    self.session.rollback()
                    continue
            if not COVER_MARKER.search(entry.title) or STREAM_MARKER.search(entry.title):
                video.status, video.fail_reason = "skipped", "不是明确标注的单曲翻唱，或是歌枠/直播"
            else:
                try:
                    metadata = await asyncio.to_thread(self.provider.metadata, entry.video_id)
                except Exception as exc:
                    self.read_failure = f"视频 {entry.video_id} 的详情（{type(exc).__name__}）"
                    video.fail_reason = f"读取失败，保留 pending 下次重试：{type(exc).__name__}"
                    logger.warning("YouTube 读取失败 video_id=%s type=%s", entry.video_id, type(exc).__name__)
                    self.session.add(video)
                    self.session.commit()
                    continue
                video.source_title = metadata.title
                if metadata.live_status in {"is_upcoming", "is_live", "post_live"}:
                    video.status, video.fail_reason = "upcoming", "首播/直播尚未结束，稍后重新检查；直播回放不会搬运"
                elif metadata.live_status != "not_live":
                    video.status, video.fail_reason = "skipped", "直播、直播回放或状态不明，不自动搬运"
                elif (metadata.published_at or entry.published_at) > utcnow():
                    video.status, video.fail_reason = "upcoming", "公开时间尚未到，稍后重新检查"
                elif not COVER_MARKER.search(metadata.title) or STREAM_MARKER.search(metadata.title):
                    video.status, video.fail_reason = "skipped", "完整标题不符合单曲翻唱规则"
                elif (metadata.published_at or entry.published_at) < monitor.started_at:
                    video.status, video.fail_reason = "baseline", "启用前的视频，不补搬历史"
                else:
                    values, reason = make_submission(metadata)
                    for key, value in values.items():
                        setattr(video, key, value)
                    video.published_at = metadata.published_at or entry.published_at
                    video.status, video.fail_reason = ("needs_review", reason) if reason else ("queued", None)
                    video.scheduled_at = utcnow() + timedelta(minutes=settings.youtube_publish_delay_minutes)
                    created += 1
                    logger.info("YouTube 翻唱入队 video_id=%s song=%s status=%s", video.video_id, video.song_name, video.status)
            video.updated_at = utcnow()
            self.session.add(video)
            self.session.commit()
        logger.info("YouTube 扫描完成 first_scan=%s feed=%s new=%s", first_scan, len(feed), created)
        return created

    async def publish_one(self) -> int:
        if not self.config.get_bool("youtube_enabled", settings.youtube_enabled) or not self.config.get_bool("youtube_auto_publish_enabled", settings.youtube_auto_publish_enabled):
            return 0
        if self.session.exec(select(YouTubeVideo).where(YouTubeVideo.status.in_(["uploading", "unknown"]))).first():
            self.config.set("youtube_auto_publish_enabled", "false")
            logger.error("YouTube 有上次未确认的投稿，已暂停视频自动投稿；请检查稿件管理，避免重复投稿")
            return 0
        video = self.session.exec(select(YouTubeVideo).where(YouTubeVideo.channel_id == self.provider.channel_id).where(YouTubeVideo.status == "queued").where(YouTubeVideo.scheduled_at <= utcnow()).order_by(YouTubeVideo.published_at.asc()).limit(1)).first()
        if video is None:
            return 0
        # Claim atomically before network I/O, including concurrent CLI/server runs.
        active = aliased(YouTubeVideo)
        busy = select(active.video_id).where(active.status.in_(["uploading", "unknown"])).exists()
        result = self.session.execute(update(YouTubeVideo).where(YouTubeVideo.video_id == video.video_id).where(YouTubeVideo.status == "queued").where(~busy).values(status="uploading", updated_at=utcnow()))
        self.session.commit()
        if result.rowcount != 1:
            return 0
        submission_started = False
        try:
            metadata = VideoMetadata(video.video_id, video.channel_id, video.source_title, video.description,
                                     video.thumbnail_url, video.published_at, "not_live", 0)
            video_path, cover_path = await asyncio.to_thread(self.provider.download, metadata)
            video.video_path, video.cover_path = str(video_path), str(cover_path)
            self.session.add(video)
            self.session.commit()
            # Settings may have been paused while the large file downloaded.
            if not self.config.get_bool("youtube_enabled", settings.youtube_enabled) or not self.config.get_bool("youtube_auto_publish_enabled", settings.youtube_auto_publish_enabled):
                video.status = "queued"
                self.session.add(video)
                self.session.commit()
                return 0
            from app.bili.video_publisher import BiliVideoPublisher
            bind = self.session.get_bind()
            def still_enabled():
                # A fresh session in the worker sees pauses made during the upload.
                with Session(bind) as check_session:
                    config = SettingsService(check_session)
                    return config.get_bool("youtube_enabled", settings.youtube_enabled) and config.get_bool("youtube_auto_publish_enabled", settings.youtube_auto_publish_enabled)
            submission_started = True
            outcome = await asyncio.to_thread(BiliVideoPublisher().publish, video, still_enabled)
            video.status, video.fail_reason = outcome.status, outcome.error
            video.screenshot_path, video.bili_url = outcome.screenshot_path, outcome.bili_url
            if outcome.status != "submitted":
                self.config.set("youtube_auto_publish_enabled", "false")
            logger.info("YouTube 投稿结果 video_id=%s status=%s", video.video_id, video.status)
        except Exception as exc:
            video.status = "unknown" if submission_started else "failed"
            video.fail_reason = f"视频处理失败：{type(exc).__name__}，请检查后手动恢复"
            self.config.set("youtube_auto_publish_enabled", "false")
            logger.error("YouTube 视频处理失败 video_id=%s type=%s；已暂停视频自动投稿", video.video_id, type(exc).__name__)
        video.updated_at = utcnow()
        self.session.add(video)
        self.session.commit()
        if video.status == "submitted" and video.video_path and not settings.youtube_keep_downloads:
            path = Path(video.video_path).resolve()
            expected = Path(settings.youtube_storage_dir).resolve() / video.video_id / f"{video.video_id}.mp4"
            if path == expected:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("已提交视频的缓存清理失败 video_id=%s", video.video_id)
        return int(video.status == "submitted")
