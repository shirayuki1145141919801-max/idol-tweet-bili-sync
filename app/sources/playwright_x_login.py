from pathlib import Path

from app.core.config import settings


def save_x_login_state() -> None:
    from playwright.sync_api import sync_playwright

    path = Path(settings.x_playwright_storage_state_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto("https://x.com", wait_until="domcontentloaded")

        print("请在浏览器中手动登录 X/Twitter。")
        print("如果出现验证码或验证提示，请手动完成；本项目不会自动处理验证码。")
        print("登录完成并能看到首页后，回到终端按 Enter 保存登录态。")
        input()

        context.storage_state(path=str(path))
        browser.close()

        print(f"X 登录态已保存到 {path}")
