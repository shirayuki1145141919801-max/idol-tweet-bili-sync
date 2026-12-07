import argparse
import asyncio
import sys
from pathlib import Path

from sqlmodel import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.logger import setup_logging
from app.db.init_db import init_db
from app.db.session import engine
from app.services.tweet_service import TweetService


async def run(limit: int) -> None:
    init_db()
    with Session(engine) as session:
        count = await TweetService(session).sync_all_idols(limit=limit)
        print(f"同步完成，新入库推文 {count} 条")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    setup_logging()
    asyncio.run(run(args.limit))


if __name__ == "__main__":
    main()
