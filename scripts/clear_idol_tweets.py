import argparse
import sys
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.db.models import Idol, PublishJob, Tweet
from app.db.session import engine


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--x-username", required=True)
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    username = args.x_username.strip().lstrip("@")
    with Session(engine) as session:
        idol = session.exec(select(Idol).where(Idol.x_username == username)).first()
        if idol is None:
            raise SystemExit(f"找不到 idol: @{username}")

        tweets = session.exec(select(Tweet).where(Tweet.idol_id == idol.id)).all()
        tweet_db_ids = [tweet.id for tweet in tweets if tweet.id is not None]
        jobs = []
        if tweet_db_ids:
            jobs = session.exec(select(PublishJob).where(PublishJob.tweet_db_id.in_(tweet_db_ids))).all()

        print(f"将删除 @{username} 的 Tweet {len(tweets)} 条，PublishJob {len(jobs)} 条。")
        if not args.yes:
            print("确认删除请加 --yes")
            return

        for job in jobs:
            session.delete(job)
        for tweet in tweets:
            session.delete(tweet)
        session.commit()
        print("已清理完成，可以重新同步。")


if __name__ == "__main__":
    main()
