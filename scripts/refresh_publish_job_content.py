import argparse
import json
import sys
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.db.models import Idol, PublishJob, Tweet
from app.db.session import engine
from app.services.risk_service import RiskService
from app.services.template_service import TemplateService
from app.services.translation_service import TranslationResult


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", type=int)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--include-published", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    if not args.job_id and not args.all:
        parser.error("请指定 --job-id 或 --all")

    with Session(engine) as session:
        statement = select(PublishJob)
        if args.job_id:
            statement = statement.where(PublishJob.id == args.job_id)
        if not args.include_published:
            statement = statement.where(PublishJob.status != "published")
        jobs = session.exec(statement.order_by(PublishJob.id.asc())).all()

        template_service = TemplateService()
        risk_service = RiskService()
        changes: list[PublishJob] = []
        for job in jobs:
            tweet = session.get(Tweet, job.tweet_db_id)
            if tweet is None:
                continue
            idol = session.get(Idol, tweet.idol_id)
            if idol is None:
                continue
            translation = TranslationResult(
                translated_text=tweet.translated_text or tweet.original_text,
                notes=[],
                uncertain=tweet.translation_uncertain,
            )
            content = template_service.render_bili_dynamic(idol, tweet, translation)
            links = template_service.external_links(tweet)
            media = []
            if tweet.media_json:
                try:
                    media = json.loads(tweet.media_json)
                except json.JSONDecodeError:
                    media = []
            risk = risk_service.score(
                {
                    "text": tweet.original_text,
                    "translated_text": tweet.translated_text,
                    "media": media,
                    "external_links": links,
                    "is_quote": tweet.is_quote,
                    "is_reply": tweet.is_reply,
                    "is_retweet": tweet.is_retweet,
                    "translation_uncertain": tweet.translation_uncertain,
                }
            )
            if job.content != content or job.risk_score != risk.score or job.risk_reasons != "\n".join(risk.reasons):
                job.content = content
                job.risk_score = risk.score
                job.risk_reasons = "\n".join(risk.reasons) if risk.reasons else None
                changes.append(job)

        print(f"将刷新 {len(changes)} 条发布任务。")
        for job in changes[:20]:
            print(f"job_id={job.id} tweet_id={job.tweet_id} risk={job.risk_score}")

        if not args.yes:
            print("确认写入请加 --yes")
            return

        for job in changes:
            session.add(job)
        session.commit()
        print("刷新完成。")


if __name__ == "__main__":
    main()
