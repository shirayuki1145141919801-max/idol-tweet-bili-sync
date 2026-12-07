import argparse
import sys
from pathlib import Path

from sqlmodel import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.logger import setup_logging
from app.db.init_db import init_db
from app.db.session import engine
from app.services.idol_service import IdolService


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--x-username", required=True)
    parser.add_argument("--disabled", action="store_true")
    args = parser.parse_args()

    setup_logging()
    init_db()
    with Session(engine) as session:
        idol = IdolService(session).create(args.name, args.x_username, enabled=not args.disabled)
        print(f"已添加 idol: id={idol.id} name={idol.name} x_username=@{idol.x_username}")


if __name__ == "__main__":
    main()
