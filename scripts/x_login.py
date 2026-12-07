import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.sources.playwright_x_login import save_x_login_state


if __name__ == "__main__":
    save_x_login_state()
