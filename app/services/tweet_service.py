import json
import logging
import re
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.core.config import settings
from app.db.models import Idol, Tweet
from app.notify.console_notifier import ConsoleNotifier
from app.services.idol_service import IdolService
from app.services.publish_queue_service import PublishQueueService
from app.services.risk_service import RiskService
from app.services.template_service import TemplateService
from app.services.translation_service import TranslationService
from app.sources.base import SourceProvider, SourceTweet
from app.sources.playwright_x_provider import PlaywrightXProvider
from app.sources.twikit_provider import TwikitProvider

logger = logging.getLogger(__name__)


def get_source_provider() -> SourceProvider:
    provider = settings.x_source_provider.lower()
    if provider == "twikit":
        return TwikitProvider()
    if provider in {"playwright_x", "playwright-x", "playwright"}:
        return PlaywrightXProvider()
    raise ValueError(f"不支持的 X_SOURCE_PROVIDER: {settings.x_source_provider}")


class TweetService:
    def __init__(self, session: Session, provider: SourceProvider | None = None) -> None:
        self.session = session
        self.provider = provider or get_source_provider()
        self.translation_service = TranslationService()
        self.template_service = TemplateService()
        self.risk_service = RiskService()
        self.queue_service = PublishQueueService(session)
        self.notifier = ConsoleNotifier()

    async def sync_all_idols(self, limit: int = 20) -> int:
        idols = IdolService(self.session).list(enabled_only=True)
        total = 0
        for idol in idols:
            try:
                total += await self.sync_idol(idol, limit=limit)
            except Exception as exc:
                logger.exception("同步 idol 失败 @%s: %s", idol.x_username, type(exc).__name__)
                await self.notifier.error(f"同步 @{idol.x_username} 失败：{type(exc).__name__}")
        return total

    async def sync_idol(self, idol: Idol, limit: int = 20) -> int:
        logger.info("开始同步 idol name=%s username=%s", idol.name, idol.x_username)
        source_tweets = await self.provider.get_user_tweets(idol.x_username, limit=limit)
        created = 0
        for source_tweet in source_tweets:
            if self._should_skip(source_tweet):
                logger.info("跳过推文 tweet_id=%s reason=%s", source_tweet.tweet_id, self._skip_reason(source_tweet))
                continue
            exists = self.session.exec(select(Tweet).where(Tweet.tweet_id == source_tweet.tweet_id)).first()
            if exists:
                logger.info("跳过重复推文 tweet_id=%s", source_tweet.tweet_id)
                exists.raw_json = json.dumps(source_tweet.raw, ensure_ascii=False, default=str) if source_tweet.raw else exists.raw_json
                exists.media_json = json.dumps(source_tweet.media, ensure_ascii=False, default=str) if source_tweet.media else exists.media_json
                exists.updated_at = datetime.utcnow()
                self.session.add(exists)
                self.session.commit()
                if settings.translation_enabled and exists.status == "fetched":
                    await self._translate_and_queue(idol, exists, source_tweet)
                    created += 1
                continue
            tweet = Tweet(
                tweet_id=source_tweet.tweet_id,
                idol_id=idol.id or 0,
                original_text=source_tweet.text,
                tweet_url=source_tweet.url,
                lang=source_tweet.lang,
                raw_json=json.dumps(source_tweet.raw, ensure_ascii=False, default=str) if source_tweet.raw else None,
                media_json=json.dumps(source_tweet.media, ensure_ascii=False, default=str) if source_tweet.media else None,
                is_reply=source_tweet.is_reply,
                is_retweet=source_tweet.is_retweet,
                is_quote=source_tweet.is_quote,
                status="fetched",
            )
            self.session.add(tweet)
            try:
                self.session.commit()
            except IntegrityError:
                self.session.rollback()
                continue
            self.session.refresh(tweet)
            logger.info("新推文入库 tweet_id=%s", tweet.tweet_id)

            if not settings.translation_enabled:
                logger.info("Translation disabled; saved original tweet only tweet_id=%s", tweet.tweet_id)
                created += 1
                continue

            await self._translate_and_queue(idol, tweet, source_tweet)
            created += 1
        return created

    async def _translate_and_queue(self, idol: Idol, tweet: Tweet, source_tweet: SourceTweet) -> None:
        avatar_url = (source_tweet.raw or {}).get("avatar_url") if source_tweet.raw else None
        if avatar_url and not idol.avatar_url:
            idol.avatar_url = str(avatar_url)
            idol.updated_at = datetime.utcnow()
            self.session.add(idol)
            self.session.commit()

        translation = await self.translation_service.translate_tweet(tweet.original_text)
        tweet.translated_text = translation.translated_text
        tweet.translation_uncertain = translation.uncertain
        tweet.status = "translated"
        tweet.updated_at = datetime.utcnow()
        self.session.add(tweet)
        self.session.commit()
        self.session.refresh(tweet)
        logger.info("翻译完成 tweet_id=%s uncertain=%s", tweet.tweet_id, tweet.translation_uncertain)

        content = self.template_service.render_bili_dynamic(idol, tweet, translation)
        external_links = self.template_service.external_links(tweet)
        risk = self.risk_service.score(
            {
                "text": tweet.original_text,
                "translated_text": tweet.translated_text,
                "media": source_tweet.media or [],
                "external_links": external_links,
                "is_quote": tweet.is_quote,
                "is_reply": tweet.is_reply,
                "is_retweet": tweet.is_retweet,
                "translation_uncertain": tweet.translation_uncertain,
            }
        )
        logger.info("风险评分 tweet_id=%s score=%s decision=%s", tweet.tweet_id, risk.score, risk.decision)
        self.queue_service.create_job(tweet, content, risk)

    def _should_skip(self, tweet: SourceTweet) -> bool:
        return bool(
            tweet.is_retweet
            or tweet.is_reply
            or tweet.is_quote
            or self._empty_or_link_only(tweet.text)
            or not tweet.tweet_id
        )

    def _skip_reason(self, tweet: SourceTweet) -> str:
        if not tweet.tweet_id:
            return "缺少 tweet_id"
        if tweet.is_retweet:
            return "转推"
        if tweet.is_reply:
            return "回复"
        if tweet.is_quote:
            return "引用推"
        if self._empty_or_link_only(tweet.text):
            return "空文本或只有链接"
        return "未知"

    def _empty_or_link_only(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return True
        return not re.sub(r"https?://\S+", "", stripped).strip()
