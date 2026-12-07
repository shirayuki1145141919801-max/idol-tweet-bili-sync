import asyncio
import argparse
import sys
from pathlib import Path

from sqlmodel import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.logger import setup_logging
from app.db.init_db import init_db
from app.db.session import engine
from app.services.publish_queue_service import PublishQueueService


async def run(job_id: int | None, force: bool, image_card: bool) -> None:
    init_db()
    with Session(engine) as session:
        service = PublishQueueService(session)
        if job_id is not None:
            content_override = None
            image_paths = None
            if image_card:
                content_override, image_paths = await service._image_card_content(job_id)
            job = await service.publish_job_by_id(
                job_id,
                force=force,
                image_paths=image_paths,
                content_override=content_override,
            )
            if job is None:
                print(f"找不到发布任务 job_id={job_id}")
                return
            print(f"发布任务 job_id={job.id} status={job.status} fail_reason={job.fail_reason or ''} screenshot={job.screenshot_path or ''}")
            return
        count = await service.publish_due_jobs(limit=1)
        print(f"发布完成，成功 {count} 条")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", type=int)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--image-card", action="store_true")
    args = parser.parse_args()
    if args.force and args.job_id is None:
        parser.error("--force 必须和 --job-id 一起使用")
    if args.image_card and args.job_id is None:
        parser.error("--image-card 必须和 --job-id 一起使用")
    setup_logging()
    asyncio.run(run(args.job_id, args.force, args.image_card))


if __name__ == "__main__":
    main()
