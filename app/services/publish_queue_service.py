import asyncio
import base64
import logging
from datetime import datetime, timedelta
from pathlib import Path

from sqlmodel import Session, func, select

from app.bili.publisher import BiliPublisher
from app.core.config import settings
from app.db.models import Idol, PublishJob, Tweet
from app.notify.console_notifier import ConsoleNotifier
from app.services.image_card_service import ImageCardService
from app.services.original_media_service import OriginalMediaService
from app.services.risk_service import RiskResult
from app.services.settings_service import SettingsService

logger = logging.getLogger(__name__)


class PublishQueueService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.settings_service = SettingsService(session)

    def create_job(self, tweet: Tweet, content: str, risk: RiskResult) -> PublishJob:
        risk_threshold = self.settings_service.get_int(
            "auto_publish_risk_threshold",
            settings.auto_publish_risk_threshold,
        )
        if risk.decision == "blocked":
            status = "blocked"
            scheduled_at = None
        elif risk.score <= risk_threshold:
            status = "queued"
            delay = self.settings_service.get_int("publish_delay_minutes", settings.publish_delay_minutes)
            scheduled_at = datetime.utcnow() + timedelta(minutes=delay)
        else:
            status = "needs_review"
            scheduled_at = None
        job = PublishJob(
            tweet_id=tweet.tweet_id,
            tweet_db_id=tweet.id or 0,
            content=content,
            risk_score=risk.score,
            risk_reasons="\n".join(risk.reasons) if risk.reasons else None,
            status=status,
            scheduled_at=scheduled_at,
        )
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        logger.info("生成发布任务 tweet_id=%s status=%s risk=%s", tweet.tweet_id, job.status, job.risk_score)
        return job

    def due_jobs(self, limit: int = 1) -> list[PublishJob]:
        if not self.settings_service.auto_publish_enabled():
            return []
        max_retry_count = self.settings_service.get_int("max_retry_count", settings.max_retry_count)
        risk_threshold = self.settings_service.get_int("auto_publish_risk_threshold", settings.auto_publish_risk_threshold)
        statement = (
            select(PublishJob)
            .where(PublishJob.status == "queued")
            .where(PublishJob.scheduled_at <= datetime.utcnow())
            .where(PublishJob.retry_count < max_retry_count)
            .where(PublishJob.risk_score <= risk_threshold)
            .order_by(PublishJob.scheduled_at.asc())
            .limit(limit)
        )
        return list(self.session.exec(statement))

    def published_today_count(self) -> int:
        start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        statement = select(func.count(PublishJob.id)).where(PublishJob.status == "published").where(PublishJob.published_at >= start)
        return int(self.session.exec(statement).one())

    async def publish_due_jobs(self, limit: int = 1) -> int:
        notifier = ConsoleNotifier()
        if not self.settings_service.auto_publish_enabled():
            logger.info("自动发布未开启，跳过发布队列")
            return 0
        max_posts = self.settings_service.get_int("max_auto_posts_per_day", settings.max_auto_posts_per_day)
        if max_posts > 0 and self.published_today_count() >= max_posts:
            logger.warning("当天自动发布数量已达到上限")
            return 0
        jobs = self.due_jobs(limit=limit)
        publisher = BiliPublisher()
        published = 0
        for job in jobs:
            if max_posts > 0 and self.published_today_count() >= max_posts:
                break
            content_override = None
            image_paths = None
            if self.settings_service.get_bool("image_card_publish_enabled", settings.image_card_publish_enabled):
                try:
                    content_override, image_paths = await self._image_card_content(job.id or 0)
                except Exception as exc:
                    job.status = "failed"
                    job.fail_reason = f"生成图片卡片失败：{type(exc).__name__}"
                    job.retry_count += 1
                    job.updated_at = datetime.utcnow()
                    self.session.add(job)
                    self.session.commit()
                    await notifier.error(f"发布失败 job_id={job.id}: {job.fail_reason}")
                    continue
            ok = await self._publish_job(
                job,
                publisher,
                notifier,
                image_paths=image_paths,
                content_override=content_override,
            )
            if ok:
                published += 1
        if self._recent_failures_count() >= 3:
            self.settings_service.set("auto_publish_enabled", "false")
            await notifier.warn("连续失败 3 次，已暂停自动发布")
        return published

    async def publish_job_by_id(
        self,
        job_id: int,
        force: bool = False,
        image_paths: list[str] | None = None,
        content_override: str | None = None,
    ) -> PublishJob | None:
        job = self.session.get(PublishJob, job_id)
        if job is None:
            return None
        if not force:
            if job.status != "queued":
                job.fail_reason = f"任务状态不是 queued：{job.status}"
                return job
            if job.scheduled_at and job.scheduled_at > datetime.utcnow():
                job.fail_reason = "任务尚未到 scheduled_at"
                return job
        await self._publish_job(job, BiliPublisher(), ConsoleNotifier(), image_paths=image_paths, content_override=content_override)
        return job

    async def _image_card_content(self, job_id: int) -> tuple[str, list[str]]:
        return await asyncio.to_thread(self._build_image_card_content, job_id)

    def _build_image_card_content(self, job_id: int) -> tuple[str, list[str]]:
        job = self.session.get(PublishJob, job_id)
        if job is None:
            raise ValueError(f"找不到发布任务 job_id={job_id}")
        tweet = self.session.get(Tweet, job.tweet_db_id)
        if tweet is None:
            raise ValueError(f"找不到推文 tweet_db_id={job.tweet_db_id}")
        idol = self.session.get(Idol, tweet.idol_id)
        if idol is None:
            raise ValueError(f"找不到偶像 idol_id={tweet.idol_id}")
        image_path = ImageCardService().render_job_card(self.session, job_id)
        image_paths = [str(image_path)]
        if self.settings_service.get_bool("original_media_publish_enabled", settings.original_media_publish_enabled):
            media_paths = OriginalMediaService().download_photo_media(tweet)
            image_paths.extend(str(path) for path in media_paths)
        image_paths = [
            str(self._ensure_upload_friendly_image(Path(path), force_reencode=index > 0))
            for index, path in enumerate(image_paths)
        ]
        content = f"""【{idol.name} 推文翻译】

翻译见图片。

原推文：{tweet.tweet_url}
来源：X / Twitter
        翻译仅供粉丝交流，如有误欢迎指正。"""
        return content, image_paths

    def _ensure_upload_friendly_image(self, path: Path, force_reencode: bool = False) -> Path:
        if not force_reencode and path.suffix.lower() in {".jpg", ".jpeg"} and path.stat().st_size <= 2_500_000:
            return path
        try:
            from playwright.sync_api import sync_playwright

            output = path.with_suffix(".upload.jpg")
            mime_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
            image_data = base64.b64encode(path.read_bytes()).decode("ascii")
            data_url = f"data:{mime_type};base64,{image_data}"
            html = f"""
            <!doctype html>
            <html>
            <body style="margin:0;background:white">
              <img src="{data_url}" style="display:block;max-width:1600px;width:auto;height:auto" />
            </body>
            </html>
            """
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1600, "height": 2200}, device_scale_factor=1)
                page.set_content(html, wait_until="load")
                page.wait_for_function(
                    "() => { const img = document.querySelector('img'); return img && img.complete && img.naturalWidth > 1; }",
                    timeout=10000,
                )
                image = page.locator("img").first
                image.screenshot(path=str(output), type="jpeg", quality=86, scale="css")
                browser.close()
            if output.exists() and output.stat().st_size > 0:
                return output
        except Exception:
            logger.exception("压缩上传图片失败 path=%s", path)
        return path

    async def _publish_job(
        self,
        job: PublishJob,
        publisher: BiliPublisher,
        notifier: ConsoleNotifier,
        image_paths: list[str] | None = None,
        content_override: str | None = None,
    ) -> bool:
        logger.info("开始发布任务 id=%s tweet_id=%s", job.id, job.tweet_id)
        job.status = "publishing"
        job.updated_at = datetime.utcnow()
        self.session.add(job)
        self.session.commit()

        publish_content = content_override or job.content
        result = await asyncio.to_thread(publisher.publish_dynamic, publish_content, image_paths)
        job.screenshot_path = result.screenshot_path
        job.updated_at = datetime.utcnow()
        if result.ok:
            job.status = "published"
            job.published_at = datetime.utcnow()
            job.fail_reason = None
            await notifier.info(f"发布成功 job_id={job.id}")
            ok = True
        else:
            job.status = "blocked" if result.error and "敏感词" in result.error else "failed"
            job.fail_reason = result.error or "发布失败"
            job.retry_count += 1
            await notifier.error(f"发布失败 job_id={job.id}: {job.fail_reason}")
            if result.error and any(word in result.error for word in ["验证码", "登录", "风险", "频繁"]):
                self.settings_service.set("auto_publish_enabled", "false")
                await notifier.warn("检测到验证、登录或风控异常，已暂停自动发布")
            ok = False
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        return ok

    def _recent_failures_count(self) -> int:
        jobs = self.session.exec(select(PublishJob).order_by(PublishJob.updated_at.desc()).limit(3)).all()
        return sum(1 for job in jobs if job.status == "failed")

    def approve(self, job_id: int) -> PublishJob | None:
        job = self.session.get(PublishJob, job_id)
        if job is None:
            return None
        self._apply_manual_approval_override(job)
        delay = self.settings_service.get_int("publish_delay_minutes", settings.publish_delay_minutes)
        job.status = "queued"
        job.scheduled_at = datetime.utcnow() + timedelta(minutes=delay)
        job.fail_reason = None
        job.updated_at = datetime.utcnow()
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        return job

    def block(self, job_id: int, reason: str = "人工阻止") -> PublishJob | None:
        job = self.session.get(PublishJob, job_id)
        if job is None:
            return None
        job.status = "blocked"
        job.fail_reason = reason
        job.updated_at = datetime.utcnow()
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        return job

    def retry(self, job_id: int) -> PublishJob | None:
        job = self.session.get(PublishJob, job_id)
        if job is None:
            return None
        self._apply_manual_approval_override(job)
        job.status = "queued"
        job.scheduled_at = datetime.utcnow()
        job.fail_reason = None
        job.updated_at = datetime.utcnow()
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        return job

    def _apply_manual_approval_override(self, job: PublishJob) -> None:
        risk_threshold = self.settings_service.get_int(
            "auto_publish_risk_threshold",
            settings.auto_publish_risk_threshold,
        )
        if job.risk_score <= risk_threshold:
            return
        original_score = job.risk_score
        marker = f"人工放行：原风险分 {original_score}，按当前阈值 {risk_threshold} 发布"
        if marker not in (job.risk_reasons or ""):
            job.risk_reasons = "\n".join(part for part in [job.risk_reasons, marker] if part)
        job.risk_score = risk_threshold
