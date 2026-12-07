import argparse
import sys
from pathlib import Path

from sqlmodel import Session, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scripts._bootstrap  # noqa: E402,F401

from app.core.config import settings
from app.db.init_db import init_db
from app.db.models import Idol
from app.db.session import engine


def fetch_avatar_url(username: str) -> str:
    from playwright.sync_api import sync_playwright

    storage_state = Path(settings.x_playwright_storage_state_path)
    if not storage_state.exists():
        raise RuntimeError(f"X 登录态不存在，请先运行 scripts/x_login.py: {storage_state}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=settings.x_playwright_headless)
        context = browser.new_context(
            storage_state=str(storage_state),
            locale="ja-JP",
            extra_http_headers={"Accept-Language": "ja-JP,ja;q=0.9,en-US;q=0.5,en;q=0.3"},
        )
        page = context.new_page()
        page.goto(f"https://x.com/{username}?lang=ja", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(8000)
        rows = page.locator("img").evaluate_all(
            """
            (imgs, username) => imgs.map(img => {
                const link = img.closest('a');
                return {
                    src: img.src || '',
                    alt: img.alt || '',
                    href: link ? link.getAttribute('href') || '' : '',
                };
            }).filter(item => item.src.includes('profile_images'))
            """,
            username,
        )
        src = None
        for row in rows:
            candidate = row.get("src") if isinstance(row, dict) else None
            href = row.get("href") if isinstance(row, dict) else ""
            if href == f"/{username}/photo" and candidate and "default_profile" not in candidate:
                src = str(candidate)
                break
        if not src:
            for row in rows:
                candidate = row.get("src") if isinstance(row, dict) else None
                if candidate and "default_profile" not in candidate:
                    src = str(candidate)
                    break
        browser.close()
        if not src:
            raise RuntimeError("没有在 X 页面找到头像图片")
        return src


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--x-username", required=True)
    args = parser.parse_args()

    init_db()
    username = args.x_username.strip().lstrip("@")
    avatar_url = fetch_avatar_url(username)
    with Session(engine) as session:
        idol = session.exec(select(Idol).where(Idol.x_username == username)).first()
        if idol is None:
            raise RuntimeError(f"数据库中没有找到 @{username}")
        idol.avatar_url = avatar_url
        session.add(idol)
        session.commit()
        print(f"已更新 @{username} 头像")


if __name__ == "__main__":
    main()
