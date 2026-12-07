import asyncio
import logging
from hashlib import sha256

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlmodel import Session

from app.core.config import settings
from app.db.session import engine
from app.notify.console_notifier import ConsoleNotifier
from app.notify.qq_notifier import QQNotifier
from app.services.publish_queue_service import PublishQueueService
from app.services.settings_service import SettingsService
from app.services.tweet_service import TweetService
from app.services.youtube_read_alert import FAILURE_COUNT_KEY, YouTubeReadAlert
from app.services.youtube_service import YouTubeService

logger = logging.getLogger(__name__)


class SchedulerService:
    def __init__(self) -> None:
        self.scheduler = AsyncIOScheduler()
        self._sync_lock = asyncio.Lock()
        self._publish_lock = asyncio.Lock()
        self._youtube_sync_lock = asyncio.Lock()
        self._youtube_notifier = (
            QQNotifier(settings.qq_bot_app_id, settings.qq_bot_client_secret, settings.qq_notify_openid)
            if settings.notify_provider.strip().lower() == "qq"
            else ConsoleNotifier()
        )
        self._youtube_additional_notifiers: dict[str, QQNotifier] = {}
        if isinstance(self._youtube_notifier, QQNotifier):
            openids = {value.strip() for value in settings.qq_notify_additional_openids.split(",")}
            for openid in sorted(openids - {"", self._youtube_notifier.user_openid}):
                suffix = sha256(openid.encode()).hexdigest()[:20]
                self._youtube_additional_notifiers[f"{FAILURE_COUNT_KEY}_{suffix}"] = QQNotifier(
                    settings.qq_bot_app_id, settings.qq_bot_client_secret, openid,
                )

    def start(self) -> None:
        with Session(engine) as session:
            YouTubeService(session).recover_interrupted_uploads()
        self.scheduler.add_job(
            self.sync_job,
            "interval",
            seconds=settings.x_poll_interval_seconds,
            id="sync_tweets",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(
            self.publish_job,
            "interval",
            seconds=settings.publish_interval_seconds,
            id="publish_due_jobs",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.add_job(self.youtube_sync_job, "interval", seconds=settings.youtube_poll_interval_seconds,
                               id="sync_youtube", replace_existing=True, max_instances=1)
        self.scheduler.add_job(self.youtube_publish_job, "interval", seconds=60,
                               id="publish_youtube", replace_existing=True, max_instances=1)
        self.scheduler.start()
        logger.info("调度器已启动")
        if isinstance(self._youtube_notifier, QQNotifier):
            logger.info("YouTube 读取告警已启用 QQ 私聊，收件人数=%d", 1 + len(self._youtube_additional_notifiers))

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
            logger.info("调度器已停止")

    async def sync_job(self) -> None:
        if self._sync_lock.locked():
            logger.info("上一次同步仍在运行，跳过本次同步")
            return
        async with self._sync_lock:
            try:
                with Session(engine) as session:
                    await TweetService(session).sync_all_idols()
            except Exception:
                logger.exception("定时同步任务失败")

    async def publish_job(self) -> None:
        if self._publish_lock.locked():
            logger.info("上一次发布仍在运行，跳过本次发布")
            return
        async with self._publish_lock:
            try:
                with Session(engine) as session:
                    await PublishQueueService(session).publish_due_jobs()
            except Exception:
                logger.exception("定时发布任务失败")

    async def youtube_sync_job(self) -> None:
        if self._youtube_sync_lock.locked():
            return
        async with self._youtube_sync_lock:
            service = None
            try:
                with Session(engine) as session:
                    service = YouTubeService(session)
                    await service.sync()
            except Exception as exc:
                logger.error("YouTube 定时扫描失败：%s", type(exc).__name__)
                if service is None or service.read_failure is None:
                    return

            notifiers = {FAILURE_COUNT_KEY: self._youtube_notifier, **self._youtube_additional_notifiers}
            for count_key, notifier in notifiers.items():
                try:
                    with Session(engine) as session:
                        await YouTubeReadAlert(SettingsService(session), notifier, count_key).record(service.read_failure)
                except Exception as exc:
                    logger.error("YouTube 读取提醒处理失败：%s", type(exc).__name__)

    async def youtube_publish_job(self) -> None:
        # Share the Bilibili lock with dynamic publishing to avoid parallel uploads.
        if self._publish_lock.locked():
            return
        async with self._publish_lock:
            try:
                with Session(engine) as session:
                    await YouTubeService(session).publish_one()
            except Exception as exc:
                logger.error("YouTube 定时投稿失败：%s", type(exc).__name__)
