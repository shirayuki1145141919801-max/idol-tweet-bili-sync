import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.logger import setup_logging
from app.db.init_db import init_db
from app.db.models import Idol, Tweet
from app.db.session import engine
from app.services.idol_service import IdolService
from app.services.tweet_service import get_source_provider


async def refresh(limit: int) -> None:
    init_db()
    provider = get_source_provider()
    updated = 0
    missing = 0
    with Session(engine) as session:
        idols = IdolService(session).list(enabled_only=True)
        for idol in idols:
            print(f"刷新 @{idol.x_username} 最近 {limit} 条推文元数据")
            source_tweets = await provider.get_user_tweets(idol.x_username, limit=limit)
            for source_tweet in source_tweets:
                tweet = session.exec(select(Tweet).where(Tweet.tweet_id == source_tweet.tweet_id)).first()
                if tweet is None:
                    missing += 1
                    continue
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

                avatar_url = (source_tweet.raw or {}).get("avatar_url") if source_tweet.raw else None
                if avatar_url and not idol.avatar_url:
                    idol.avatar_url = str(avatar_url)
                    idol.updated_at = datetime.utcnow()
                    session.add(idol)
                updated += 1
        session.commit()
    print(f"刷新完成：更新已有推文 {updated} 条，抓到但数据库中不存在 {missing} 条")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    setup_logging()
    asyncio.run(refresh(args.limit))


if __name__ == "__main__":
    main()
