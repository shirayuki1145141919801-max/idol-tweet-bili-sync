import argparse
import sys
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.db.models import PublishJob, Tweet
from app.db.session import engine
from app.services.original_media_service import OriginalMediaService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tweet-id")
    parser.add_argument("--job-id", type=int)
    args = parser.parse_args()
    if not args.tweet_id and not args.job_id:
        parser.error("请指定 --tweet-id 或 --job-id")

    with Session(engine) as session:
        tweet: Tweet | None = None
        if args.job_id:
            job = session.get(PublishJob, args.job_id)
            if job is None:
                raise RuntimeError(f"找不到发布任务 job_id={args.job_id}")
            tweet = session.get(Tweet, job.tweet_db_id)
        else:
            tweet = session.exec(select(Tweet).where(Tweet.tweet_id == args.tweet_id)).first()
        if tweet is None:
            raise RuntimeError("找不到推文")

        service = OriginalMediaService()
        items = service.backfill_photo_urls(tweet)
        session.add(tweet)
        session.commit()
        print(f"已补抓 tweet_id={tweet.tweet_id} 图片 {len(items)} 张")
        for item in items:
            print(item["url"])


if __name__ == "__main__":
    main()
