import argparse
import sys
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.config import settings
from app.db.models import PublishJob
from app.db.session import engine
from app.services.settings_service import SettingsService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--threshold", type=int)
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    with Session(engine) as session:
        settings_service = SettingsService(session)
        threshold = args.threshold
        if threshold is None:
            threshold = settings_service.get_int("auto_publish_risk_threshold", settings.auto_publish_risk_threshold)

        jobs = session.exec(
            select(PublishJob).where(PublishJob.status.in_(["queued", "needs_review"]))
        ).all()
        changes: list[tuple[int | None, str, str, int]] = []
        for job in jobs:
            force_review = "默认需要人工审核" in (job.risk_reasons or "")
            new_status = "queued" if job.risk_score <= threshold and not force_review else "needs_review"
            if job.status != new_status:
                changes.append((job.id, job.status, new_status, job.risk_score))

        print(f"阈值：{threshold}")
        print(f"将重分类 {len(changes)} 条发布任务。")
        for job_id, old_status, new_status, risk_score in changes[:20]:
            print(f"job_id={job_id} risk={risk_score} {old_status} -> {new_status}")

        if not args.yes:
            print("确认修改请加 --yes")
            return

        for job in jobs:
            force_review = "默认需要人工审核" in (job.risk_reasons or "")
            job.status = "queued" if job.risk_score <= threshold and not force_review else "needs_review"
            session.add(job)
        session.commit()
        print("重分类完成。")


if __name__ == "__main__":
    main()
