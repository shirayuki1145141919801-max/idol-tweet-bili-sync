import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.config import settings
from app.core.logger import setup_logging
from app.db.init_db import init_db
from app.db.models import Idol, PublishJob, Tweet
from app.db.session import engine
from app.services.original_media_service import OriginalMediaService
from app.services.risk_service import RiskService
from app.services.settings_service import SettingsService
from app.services.template_service import TemplateService
from app.services.translation_service import TranslationService
from app.services.tweet_service import get_source_provider
from app.sources.base import SourceTweet


def should_skip(tweet: SourceTweet) -> bool:
    text = tweet.text.strip()
    text_without_links = re.sub(r"https?://\S+", "", text).strip()
    return bool(
        tweet.is_retweet
        or tweet.is_reply
        or tweet.is_quote
        or not tweet.tweet_id
        or not text_without_links
    )


def media_from_tweet(tweet: Tweet) -> list[dict]:
    if not tweet.media_json:
        return []
    try:
        media = json.loads(tweet.media_json)
    except json.JSONDecodeError:
        return []
    return media if isinstance(media, list) else []


async def maybe_backfill_media(tweet: Tweet) -> None:
    media_service = OriginalMediaService()
    if not media_service.has_photo_without_url(tweet):
        return
    urls = await asyncio.to_thread(media_service.fetch_photo_urls, tweet.tweet_url, tweet.tweet_id)
    if urls:
        tweet.media_json = json.dumps([{"type": "photo", "url": url} for url in urls], ensure_ascii=False)


async def queue_recent(
    username: str,
    limit: int,
    start_delay_minutes: int,
    interval_minutes: int,
    auto_approve: bool,
    yes: bool,
) -> None:
    init_db()
    provider = get_source_provider()
    source_tweets = await provider.get_user_tweets(username, limit=limit)

    with Session(engine) as session:
        idol = session.exec(select(Idol).where(Idol.x_username == username)).first()
        if idol is None:
            raise RuntimeError(f"数据库中没有找到 @{username}，请先添加偶像账号")

        template_service = TemplateService()
        translation_service = TranslationService()
        risk_service = RiskService()
        settings_service = SettingsService(session)
        threshold = settings_service.get_int("auto_publish_risk_threshold", settings.auto_publish_risk_threshold)

        start_at = datetime.utcnow() + timedelta(minutes=start_delay_minutes)
        scheduled_slot = 0
        planned: list[tuple[int | None, str, str, int, datetime | None]] = []
        skipped: list[tuple[str, str]] = []

        for source_tweet in source_tweets:
            if should_skip(source_tweet):
                skipped.append((source_tweet.tweet_id or "-", "跳过转推/回复/引用/空文本"))
                continue

            tweet = session.exec(select(Tweet).where(Tweet.tweet_id == source_tweet.tweet_id)).first()
            if tweet is None:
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
                session.add(tweet)
                session.commit()
                session.refresh(tweet)
            else:
                tweet.original_text = source_tweet.text or tweet.original_text
                tweet.tweet_url = source_tweet.url or tweet.tweet_url
                tweet.lang = source_tweet.lang or tweet.lang
                tweet.raw_json = json.dumps(source_tweet.raw, ensure_ascii=False, default=str) if source_tweet.raw else tweet.raw_json
                tweet.media_json = json.dumps(source_tweet.media, ensure_ascii=False, default=str) if source_tweet.media else tweet.media_json
                tweet.is_reply = source_tweet.is_reply
                tweet.is_retweet = source_tweet.is_retweet
                tweet.is_quote = source_tweet.is_quote
                tweet.updated_at = datetime.utcnow()
                session.add(tweet)
                session.commit()
                session.refresh(tweet)

            avatar_url = (source_tweet.raw or {}).get("avatar_url") if source_tweet.raw else None
            if avatar_url and not idol.avatar_url:
                idol.avatar_url = str(avatar_url)
                idol.updated_at = datetime.utcnow()
                session.add(idol)
                session.commit()

            await maybe_backfill_media(tweet)
            session.add(tweet)
            session.commit()
            session.refresh(tweet)

            if not tweet.translated_text or tweet.status == "fetched":
                translation = await translation_service.translate_tweet(tweet.original_text)
                tweet.translated_text = translation.translated_text
                tweet.translation_uncertain = translation.uncertain
                tweet.status = "translated"
                tweet.updated_at = datetime.utcnow()
                session.add(tweet)
                session.commit()
                session.refresh(tweet)

            content = template_service.render_bili_dynamic(
                idol,
                tweet,
                translation_service_result(tweet),
            )
            risk = risk_service.score(
                {
                    "text": tweet.original_text,
                    "translated_text": tweet.translated_text,
                    "media": media_from_tweet(tweet),
                    "external_links": template_service.external_links(tweet),
                    "is_quote": tweet.is_quote,
                    "is_reply": tweet.is_reply,
                    "is_retweet": tweet.is_retweet,
                    "translation_uncertain": tweet.translation_uncertain,
                }
            )

            job = session.exec(
                select(PublishJob).where(PublishJob.tweet_id == tweet.tweet_id).order_by(PublishJob.id.desc())
            ).first()
            if job and job.status == "published":
                skipped.append((tweet.tweet_id, f"已发布 job_id={job.id}"))
                continue
            if job is None:
                job = PublishJob(tweet_id=tweet.tweet_id, tweet_db_id=tweet.id or 0, content=content)

            job.content = content
            job.risk_score = risk.score
            job.risk_reasons = "\n".join(risk.reasons) if risk.reasons else None
            job.fail_reason = None
            job.retry_count = 0
            job.updated_at = datetime.utcnow()

            if risk.decision == "blocked":
                job.status = "blocked"
                job.scheduled_at = None
            elif auto_approve or risk.score <= threshold:
                job.status = "queued"
                job.scheduled_at = start_at + timedelta(minutes=scheduled_slot * interval_minutes)
                scheduled_slot += 1
            else:
                job.status = "needs_review"
                job.scheduled_at = None

            session.add(job)
            if yes:
                session.commit()
                session.refresh(job)
            planned.append((job.id, tweet.tweet_id, job.status, job.risk_score, job.scheduled_at))

        if not yes:
            session.rollback()

    print(f"抓到最近推文 {len(source_tweets)} 条")
    print(f"计划处理 {len(planned)} 条，跳过 {len(skipped)} 条")
    for job_id, tweet_id, status, risk_score, scheduled_at in planned:
        print(f"job_id={job_id} tweet_id={tweet_id} status={status} risk={risk_score} scheduled_at={scheduled_at}")
    for tweet_id, reason in skipped:
        print(f"skip tweet_id={tweet_id} reason={reason}")
    if not yes:
        print("这是预览，确认写入请加 --yes")


def translation_service_result(tweet: Tweet):
    from app.services.translation_service import TranslationResult

    return TranslationResult(
        translated_text=tweet.translated_text or tweet.original_text,
        notes=[],
        uncertain=tweet.translation_uncertain,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--x-username", default="kanon_alise")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--start-delay-minutes", type=int, default=2)
    parser.add_argument("--interval-minutes", type=int, default=10)
    parser.add_argument("--auto-approve", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    setup_logging()
    asyncio.run(
        queue_recent(
            username=args.x_username.strip().lstrip("@"),
            limit=args.limit,
            start_delay_minutes=args.start_delay_minutes,
            interval_minutes=args.interval_minutes,
            auto_approve=args.auto_approve,
            yes=args.yes,
        )
    )


if __name__ == "__main__":
    main()
