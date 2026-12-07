from pathlib import Path

from app.core.config import settings


def save_bili_login_state() -> None:
    from playwright.sync_api import sync_playwright

    path = Path(settings.bili_storage_state_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto("https://www.bilibili.com", wait_until="domcontentloaded")

        print("请在浏览器中手动登录 Bilibili。")
        print("登录完成后回到终端按 Enter 保存登录态。")
        input()

        context.storage_state(path=str(path))
        browser.close()

        print(f"登录态已保存到 {path}")
