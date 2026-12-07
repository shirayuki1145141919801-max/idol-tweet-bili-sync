import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.logger import setup_logging
from app.db.init_db import init_db
from app.db.models import Tweet
from app.db.session import engine
from app.services.translation_service import TranslationService


async def run(tweet_id: str | None) -> None:
    init_db()
    with Session(engine) as session:
        statement = select(Tweet).where(Tweet.translated_text == None).order_by(Tweet.created_at.asc())  # noqa: E711
        if tweet_id:
            statement = select(Tweet).where(Tweet.tweet_id == tweet_id)
        tweet = session.exec(statement).first()
        if tweet is None:
            print("没有需要翻译的推文")
            return
        result = await TranslationService().translate_tweet(tweet.original_text)
        tweet.translated_text = result.translated_text
        tweet.translation_uncertain = result.uncertain
        tweet.status = "translated"
        tweet.updated_at = datetime.utcnow()
        session.add(tweet)
        session.commit()
        print(f"翻译完成 tweet_id={tweet.tweet_id} uncertain={tweet.translation_uncertain}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tweet-id")
    args = parser.parse_args()
    setup_logging()
    asyncio.run(run(args.tweet_id))


if __name__ == "__main__":
    main()
