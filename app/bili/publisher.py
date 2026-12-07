import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.core.config import settings


ABNORMAL_KEYWORDS = [
    "验证码",
    "请完成验证",
    "登录已失效",
    "请先登录",
    "内容包含敏感词",
    "发布失败",
    "操作过于频繁",
    "账号异常",
    "风险",
]

EDITOR_SELECTORS = [
    ".bili-rich-textarea__inner[contenteditable]",
    ".bili-rich-textarea__inner",
    ".bili-rich-textarea",
    ".bili-dyn-publishing__input",
    "[contenteditable]",
    "div[contenteditable='true']",
    "textarea",
    ".editor",
    ".input-box",
]

PUBLISH_BUTTON_SELECTORS = [
    ".bili-dyn-publishing__action.launcher",
    ".bili-dyn-publishing__action:has-text('发布')",
    "button:has-text('发布')",
    "text=发布",
]


@dataclass
class PublishResult:
    ok: bool
    error: str | None = None
    screenshot_path: str | None = None


class BiliPublisher:
    def publish_dynamic(self, content: str, image_paths: list[str] | None = None) -> PublishResult:
        storage_state = Path(settings.bili_storage_state_path)
        if not storage_state.exists():
            return PublishResult(ok=False, error=f"Bilibili 登录态不存在，请先运行 scripts/bili_login.py: {storage_state}")

        screenshot_dir = Path(settings.bili_screenshot_dir)
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        screenshot_path = screenshot_dir / f"bili-publish-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}.png"

        try:
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            from playwright.sync_api import sync_playwright
        except Exception as exc:  # pragma: no cover
            return PublishResult(ok=False, error=f"Playwright 不可用：{type(exc).__name__}", screenshot_path=None)

        browser = None
        page = None
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=settings.bili_headless)
                context = browser.new_context(storage_state=str(storage_state))
                context.grant_permissions(
                    ["clipboard-read", "clipboard-write"],
                    origin=settings.bili_dynamic_url,
                )
                page = context.new_page()
                page.goto(settings.bili_dynamic_url, wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_load_state("networkidle", timeout=10000)
                except Exception:
                    pass
                page.wait_for_timeout(3000)

                abnormal = self._find_abnormal_text(page)
                if abnormal:
                    self._screenshot(page, screenshot_path)
                    browser.close()
                    return PublishResult(ok=False, error=abnormal, screenshot_path=str(screenshot_path))

                editor_error = self._fill_editor(page, content)
                if editor_error:
                    self._screenshot(page, screenshot_path)
                    browser.close()
                    return PublishResult(ok=False, error=editor_error, screenshot_path=str(screenshot_path))

                if image_paths:
                    upload_error = self._upload_images(page, image_paths)
                    if upload_error:
                        self._screenshot(page, screenshot_path)
                        browser.close()
                        return PublishResult(ok=False, error=upload_error, screenshot_path=str(screenshot_path))

                page.wait_for_timeout(random.randint(3000, 10000))
                abnormal = self._find_abnormal_text(page)
                if abnormal:
                    self._screenshot(page, screenshot_path)
                    browser.close()
                    return PublishResult(ok=False, error=abnormal, screenshot_path=str(screenshot_path))

                button = self._find_publish_button(page)
                if button is None:
                    self._screenshot(page, screenshot_path)
                    browser.close()
                    return PublishResult(ok=False, error="找不到发布按钮，可能是页面结构变化", screenshot_path=str(screenshot_path))

                try:
                    button.click(timeout=5000)
                except PlaywrightTimeoutError:
                    self._screenshot(page, screenshot_path)
                    browser.close()
                    return PublishResult(ok=False, error="点击发布按钮超时", screenshot_path=str(screenshot_path))

                confirm_error = self._handle_confirm_dialog(page)
                if confirm_error:
                    self._screenshot(page, screenshot_path)
                    browser.close()
                    return PublishResult(ok=False, error=confirm_error, screenshot_path=str(screenshot_path))

                if self._editor_still_contains_content(page, content):
                    self._click_possible_confirm_button_by_dom(page, content)
                    if self._editor_still_contains_content(page, content):
                        self._click_possible_confirm_button_by_position(page, content)
                    page.wait_for_timeout(5000)

                page.wait_for_timeout(5000)
                abnormal = self._find_abnormal_text(page)
                has_blocking_dialog = self._has_blocking_dialog(page)
                still_has_content = self._editor_still_contains_content(page, content)
                self._screenshot(page, screenshot_path)
                browser.close()
                if abnormal:
                    return PublishResult(ok=False, error=abnormal, screenshot_path=str(screenshot_path))
                if has_blocking_dialog:
                    return PublishResult(ok=False, error="发布后仍停留在确认弹窗，未确认发布成功", screenshot_path=str(screenshot_path))
                if still_has_content:
                    return PublishResult(ok=False, error="发布后编辑器仍保留正文，未确认发布成功", screenshot_path=str(screenshot_path))
                return PublishResult(ok=True, screenshot_path=str(screenshot_path))
        except Exception as exc:
            if page is not None:
                self._screenshot(page, screenshot_path)
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass
            return PublishResult(
                ok=False,
                error=f"发布流程异常：{type(exc).__name__}: {str(exc)[:500]}",
                screenshot_path=str(screenshot_path) if screenshot_path.exists() else None,
            )

    def _find_abnormal_text(self, page) -> str | None:
        try:
            text = page.locator("body").inner_text(timeout=5000)
        except Exception:
            return None
        for keyword in ABNORMAL_KEYWORDS:
            if keyword in text:
                return f"页面出现异常提示：{keyword}"
        if "登录" in text and "投稿" in text and "动态" not in text:
            return "疑似未登录或登录态失效"
        return None

    def _fill_editor(self, page, content: str) -> str | None:
        errors: list[str] = []
        for _ in range(3):
            self._prepare_editor_area(page)
            for selector in EDITOR_SELECTORS:
                locator = page.locator(selector).first
                try:
                    if locator.count() == 0:
                        continue
                    locator.click(timeout=3000)
                    if self._type_multiline_editor_content(page, locator, content):
                        return None
                    if self._paste_editor_content(page, locator, content):
                        return None
                    if self._fill_editor_content(locator, content) or self._page_contains_content(page, content):
                        return None
                    errors.append(f"{selector}: 输入后校验失败，编辑器未完整接收正文")
                except Exception as exc:
                    errors.append(f"{selector}: {type(exc).__name__}: {str(exc)[:120]}")
                    continue
            page.wait_for_timeout(1000)
        detail = " | ".join(errors[:3])
        return f"找不到或无法填写动态输入框，可能是页面结构变化。{detail}"

    def _prepare_editor_area(self, page) -> None:
        try:
            page.evaluate("window.scrollTo(0, 0)")
        except Exception:
            pass
        for selector in [
            ".bili-dyn-publishing",
            ".bili-rich-textarea__inner",
            "[contenteditable]",
            "textarea",
        ]:
            try:
                page.locator(selector).first.wait_for(state="attached", timeout=5000)
                return
            except Exception:
                continue

    def _type_multiline_editor_content(self, page, locator, content: str) -> bool:
        try:
            locator.click(timeout=3000)
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            lines = content.splitlines()
            for index, line in enumerate(lines):
                if line:
                    page.keyboard.insert_text(line)
                if index < len(lines) - 1:
                    page.keyboard.press("Enter")
            page.wait_for_timeout(1000)
            return self._editor_contains_content(locator, content) or self._page_contains_content(page, content)
        except Exception:
            return False

    def _paste_editor_content(self, page, locator, content: str) -> bool:
        try:
            page.evaluate("text => navigator.clipboard.writeText(text)", content)
            locator.click(timeout=3000)
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            page.keyboard.press("Control+V")
            page.wait_for_timeout(1000)
            return self._editor_contains_content(locator, content) or self._page_contains_content(page, content)
        except Exception:
            return False

    def _fill_editor_content(self, locator, content: str) -> bool:
        try:
            locator.fill(content, timeout=3000)
            return self._editor_contains_content(locator, content)
        except Exception:
            return False

    def _editor_contains_content(self, locator, content: str) -> bool:
        try:
            actual = locator.inner_text(timeout=1000)
        except Exception:
            return False
        required_parts = [part.strip() for part in content.splitlines() if part.strip()]
        if not required_parts:
            return False
        matched = sum(1 for part in required_parts[:8] if part in actual)
        return matched >= min(3, len(required_parts))

    def _page_contains_content(self, page, content: str) -> bool:
        try:
            actual = page.locator("body").inner_text(timeout=1000)
        except Exception:
            return False
        required_parts = [part.strip() for part in content.splitlines() if part.strip()]
        if not required_parts:
            return False
        matched = sum(1 for part in required_parts[:8] if part in actual)
        return matched >= min(3, len(required_parts))

    def _find_publish_button(self, page):
        for selector in PUBLISH_BUTTON_SELECTORS:
            locator = page.locator(selector).first
            try:
                if locator.count() > 0 and locator.is_visible(timeout=3000):
                    return locator
            except Exception:
                continue
        try:
            button = page.get_by_role("button", name="发布")
            if button.is_visible(timeout=3000):
                return button
        except Exception:
            return None
        return None

    def _upload_images(self, page, image_paths: list[str]) -> str | None:
        files = [str(Path(path).resolve()) for path in image_paths]
        missing = [path for path in files if not Path(path).exists()]
        if missing:
            return f"图片文件不存在：{missing[0]}"

        preview_count_before_all = self._preview_image_count(page)
        for index, file in enumerate(files, start=1):
            error = self._upload_single_image(page, file, index, len(files))
            if error:
                return error

        expected_count = preview_count_before_all + len(files)
        actual_count = self._preview_image_count(page)
        if actual_count < expected_count:
            return f"图片上传数量不完整：需要 {len(files)} 张，发布框中确认 {actual_count - preview_count_before_all} 张"
        return None

    def _upload_single_image(self, page, file: str, index: int, total: int) -> str | None:
        preview_count_before = self._preview_image_count(page)
        upload_button = self._find_image_upload_button(page)
        if upload_button is not None:
            if self._click_upload_button_and_set_files(page, upload_button, [file]):
                error = self._wait_for_image_upload(page, preview_count_before)
                if error is None:
                    return None
                return f"第 {index}/{total} 张图片上传失败：{Path(file).name}：{error}"

        if self._set_files_on_existing_inputs(page, [file]):
            error = self._wait_for_image_upload(page, preview_count_before)
            if error is None:
                return None
            return f"第 {index}/{total} 张图片上传失败：{Path(file).name}：{error}"
        return f"第 {index}/{total} 张图片上传失败：找不到图片上传控件，可能是 Bilibili 页面结构变化"

    def _click_upload_button_and_set_files(self, page, upload_button, files: list[str]) -> bool:
        file_was_set = {"ok": False}

        def handle_file_chooser(file_chooser) -> None:
            file_chooser.set_files(files)
            file_was_set["ok"] = True

        page.once("filechooser", handle_file_chooser)
        try:
            upload_button.click(timeout=3000)
            for _ in range(20):
                page.wait_for_timeout(250)
                if file_was_set["ok"]:
                    return True
        except Exception:
            pass

        try:
            with page.expect_file_chooser(timeout=5000) as file_chooser_info:
                upload_button.click(timeout=3000)
            file_chooser = file_chooser_info.value
            file_chooser.set_files(files)
            return True
        except Exception:
            return False

    def _set_files_on_existing_inputs(self, page, files: list[str]) -> bool:
        inputs = page.locator("input[type='file']")
        try:
            count = min(inputs.count(), 20)
        except Exception:
            return False
        for index in range(count):
            input_locator = inputs.nth(index)
            try:
                accept = input_locator.get_attribute("accept") or ""
                if accept and not any(marker in accept.lower() for marker in ["image", "jpg", "jpeg", "png", "*"]):
                    continue
                input_locator.set_input_files(files, timeout=5000)
                page.wait_for_timeout(3000)
                return True
            except Exception:
                continue
        return False

    def _find_image_upload_button(self, page):
        add_button = page.locator(".bili-pics-uploader__add").first
        try:
            if add_button.count() > 0 and add_button.is_visible(timeout=1000):
                return add_button
        except Exception:
            pass

        pic_tool = page.locator(".bili-dyn-publishing__tools__item.pic").first
        try:
            if pic_tool.count() > 0 and pic_tool.is_visible(timeout=1000):
                pic_tool.click(timeout=3000)
                page.wait_for_timeout(1000)
                add_button = page.locator(".bili-pics-uploader__add").first
                if add_button.count() > 0 and add_button.is_visible(timeout=3000):
                    return add_button
        except Exception:
            pass

        selectors = [
            ".bili-pics-uploader__add",
            "button:has-text('图片')",
            "button:has-text('上传图片')",
            "[role='button']:has-text('图片')",
            "[aria-label*='图片']",
            "[title*='图片']",
            "[class*='image']",
            "[class*='upload']",
        ]
        for selector in selectors:
            locator = page.locator(selector).first
            try:
                if locator.count() > 0 and locator.is_visible(timeout=1000):
                    return locator
            except Exception:
                continue
        return None

    def _wait_for_image_upload(self, page, preview_count_before: int) -> str | None:
        for _ in range(45):
            page.wait_for_timeout(1000)
            abnormal = self._find_abnormal_text(page)
            if abnormal:
                return abnormal
            try:
                body = page.locator("body").inner_text(timeout=1000)
            except Exception:
                body = ""
            if "上传中" in body or "上传失败" in body:
                if "上传失败" in body:
                    return "图片上传失败"
                continue
            if self._uploading_image_count(page) > 0:
                continue
            if self._failed_image_count(page) > 0:
                return "图片上传失败"
            if self._preview_image_count(page) > preview_count_before:
                return None
        return "图片上传后未确认预览出现"

    def _preview_image_count(self, page) -> int:
        try:
            return int(
                page.evaluate(
                    """
                    () => {
                        const root = document.querySelector('.bili-dyn-publishing') || document.body;
                        const selectors = [
                            '.bili-pics-uploader__item.success',
                            '.bili-pics-uploader__item[class*="success"]',
                            '.bili-pics-uploader-item-preview[status="SUCCESS"]'
                        ];
                        const buckets = new Set();
                        const visible = (el) => {
                            const rect = el.getBoundingClientRect();
                            const style = window.getComputedStyle(el);
                            return rect.width > 20 && rect.height > 20
                                && rect.bottom > 0 && rect.top < window.innerHeight
                                && style.display !== 'none'
                                && style.visibility !== 'hidden'
                                && Number(style.opacity || 1) > 0.1;
                        };
                        for (const selector of selectors) {
                            for (const el of root.querySelectorAll(selector)) {
                                if (!visible(el)) continue;
                                const cls = String(el.className || '');
                                const status = el.getAttribute('status') || '';
                                if (cls.includes('loading') || cls.includes('error') || status === 'LOADING') continue;
                                const style = window.getComputedStyle(el);
                                const src = el.getAttribute('src') || '';
                                const bg = style.backgroundImage || '';
                                const bucket = el.closest('.bili-pics-uploader__item')
                                    || el.closest('[class*="uploader"][class*="item"]')
                                    || el.closest('[class*="preview"]')
                                    || el;
                                const bucketCls = String(bucket.className || '');
                                if (!bucketCls.includes('success') && status !== 'SUCCESS') continue;
                                if (!src && (!bg || bg === 'none') && !bucket.querySelector('[style*="background-image"], img')) continue;
                                buckets.add(bucket);
                            }
                        }
                        return buckets.size;
                    }
                    """
                )
            )
        except Exception:
            return 0

    def _uploading_image_count(self, page) -> int:
        return self._image_status_count(page, "loading")

    def _failed_image_count(self, page) -> int:
        return self._image_status_count(page, "error")

    def _image_status_count(self, page, status: str) -> int:
        try:
            return int(
                page.evaluate(
                    """
                    status => {
                        const root = document.querySelector('.bili-dyn-publishing') || document.body;
                        const selector = `.bili-pics-uploader__item.${status}, .bili-pics-uploader__item[class*="${status}"]`;
                        let count = 0;
                        for (const el of root.querySelectorAll(selector)) {
                            const rect = el.getBoundingClientRect();
                            const style = window.getComputedStyle(el);
                            if (rect.width > 20 && rect.height > 20
                                && rect.bottom > 0 && rect.top < window.innerHeight
                                && style.display !== 'none'
                                && style.visibility !== 'hidden'
                                && Number(style.opacity || 1) > 0.1) {
                                count += 1;
                            }
                        }
                        return count;
                    }
                    """,
                    status,
                )
            )
        except Exception:
            return 0

    def _handle_confirm_dialog(self, page) -> str | None:
        for _ in range(8):
            page.wait_for_timeout(1000)
            if self._has_blocking_dialog(page):
                break
        else:
            return None

        selectors = [
            ".bili-popup-modal__button.confirm",
            ".bili-popup-modal__button:has-text('我已')",
            ".bili-popup-modal__button:has-text('知道')",
            ".bili-popup-modal__button:has-text('发布')",
            "[class*='confirm']:has-text('我已')",
            "[class*='button']:has-text('我已')",
            "[class*='button']:has-text('发布')",
            ".bili-button.primary:has-text('确认')",
            ".bili-button.primary:has-text('确定')",
            ".bili-button.primary:has-text('同意')",
            ".bili-button.primary:has-text('继续')",
            "button:has-text('确认')",
            "button:has-text('确定')",
            "text=我已了解",
            "text=我已知晓",
            "text=已阅读",
            "text=我知道了",
            "text=同意并发布",
            "text=继续发布",
            "text=确认发布",
            "text=确认",
            "text=确定",
            "text=同意",
        ]
        for selector in selectors:
            locator = page.locator(selector).last
            try:
                if locator.count() > 0 and locator.is_visible(timeout=1000):
                    locator.click(timeout=3000)
                    page.wait_for_timeout(2000)
                    if self._has_blocking_dialog(page):
                        return "已点击确认按钮，但确认弹窗仍未关闭"
                    return None
            except Exception:
                continue
        return "出现发布确认弹窗，但找不到确认按钮"

    def _has_blocking_dialog(self, page) -> bool:
        try:
            body_text = page.locator("body").inner_text(timeout=1000)
            dialog_keywords = [
                "中等学校网络信息内容生态治理规定",
                "网络信息内容生态治理规定",
                "未成年人网络保护条例",
                "发布确认",
                "确认发布",
                "继续发布",
                "我已了解",
            ]
            if any(keyword in body_text for keyword in dialog_keywords):
                return True
        except Exception:
            pass
        selectors = [
            ".bili-popup-modal",
            ".bili-modal",
            "[role='dialog']",
            ".bili-dialog",
        ]
        for selector in selectors:
            locator = page.locator(selector).first
            try:
                if locator.count() > 0 and locator.is_visible(timeout=500):
                    return True
            except Exception:
                continue
        return False

    def _editor_still_contains_content(self, page, content: str) -> bool:
        for selector in EDITOR_SELECTORS:
            locator = page.locator(selector).first
            try:
                if locator.count() > 0 and self._editor_contains_content(locator, content):
                    return True
            except Exception:
                continue
        return False

    def _click_possible_confirm_button_by_dom(self, page, content: str) -> None:
        candidates = [
            "button",
            "[role='button']",
            "a",
            "div",
            "span",
        ]
        for selector in candidates:
            locator = page.locator(selector)
            try:
                count = min(locator.count(), 250)
            except Exception:
                continue
            for index in range(count):
                element = locator.nth(index)
                try:
                    score = element.evaluate(
                        """
                        el => {
                            const rect = el.getBoundingClientRect();
                            const style = window.getComputedStyle(el);
                            const text = (el.innerText || el.textContent || '').trim();
                            const visible = rect.width >= 30 && rect.height >= 18
                                && rect.bottom > 0 && rect.top < window.innerHeight
                                && style.visibility !== 'hidden'
                                && style.display !== 'none'
                                && Number(style.opacity || 1) > 0.2;
                            if (!visible) return 0;
                            const bg = style.backgroundColor || '';
                            const color = style.color || '';
                            const cls = String(el.className || '');
                            const isUpperDialog = rect.top < window.innerHeight * 0.55
                                && rect.left > window.innerWidth * 0.2
                                && rect.right < window.innerWidth * 0.8;
                            const isBlueOrPink = /rgb\\((0|23|24|29|32|64|77|251),\\s*(128|161|162|172|181|189|190),\\s*(214|229|231|233|234|235|238)\\)/.test(bg)
                                || bg.includes('251, 114, 153')
                                || bg.includes('0, 161, 214')
                                || bg.includes('0, 174, 236')
                                || bg.includes('23, 162, 184');
                            const textHint = /确认|确定|同意|继续|发布|已知|知晓|我知道|agree|confirm|continue|publish/i.test(text);
                            const classHint = /primary|confirm|ok|sure|active|submit|blue|pink/i.test(cls);
                            let score = 0;
                            if (isUpperDialog) score += 3;
                            if (isBlueOrPink) score += 4;
                            if (textHint) score += 3;
                            if (classHint) score += 2;
                            if (rect.width >= 60 && rect.width <= 180 && rect.height >= 24 && rect.height <= 60) score += 1;
                            if (/取消|关闭|返回|cancel/i.test(text)) score -= 6;
                            return score;
                        }
                        """
                    )
                    if score < 5:
                        continue
                    element.scroll_into_view_if_needed(timeout=1000)
                    element.click(timeout=2000)
                    page.wait_for_timeout(3000)
                    if not self._editor_still_contains_content(page, content):
                        return
                except Exception:
                    continue

    def _click_possible_confirm_button_by_position(self, page, content: str) -> None:
        try:
            viewport = page.viewport_size or {"width": 1280, "height": 720}
            candidates = [
                (viewport["width"] / 2 - 76, 282),
                (viewport["width"] / 2 - 56, 282),
                (viewport["width"] / 2 - 36, 282),
                (viewport["width"] / 2 - 76, 264),
                (viewport["width"] / 2 - 56, 264),
                (viewport["width"] / 2 - 76, 300),
                (viewport["width"] / 2 - 56, 300),
            ]
            for x, y in candidates:
                page.mouse.click(x, y)
                page.wait_for_timeout(3000)
                if not self._editor_still_contains_content(page, content):
                    return
        except Exception:
            pass

    def _screenshot(self, page, path: Path) -> None:
        try:
            page.screenshot(path=str(path), full_page=True)
        except Exception:
            pass
