import argparse
import sys
from pathlib import Path

from sqlmodel import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.db.session import engine
from app.services.image_card_service import ImageCardService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", type=int, required=True)
    args = parser.parse_args()

    with Session(engine) as session:
        path = ImageCardService().render_job_card(session, args.job_id)
    print(f"图片已生成: {path}")


if __name__ == "__main__":
    main()
