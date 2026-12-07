import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.logger import setup_logging
from app.db.init_db import init_db


def main() -> None:
    setup_logging()
    init_db()
    print("数据库初始化完成")


if __name__ == "__main__":
    main()
