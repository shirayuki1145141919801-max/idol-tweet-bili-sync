"""Submit a video through the logged-in Bilibili creator website."""
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import settings
from app.db.models import YouTubeVideo, utcnow


class VideoFormError(RuntimeError):
    pass


@dataclass
class VideoPublishResult:
    status: str
    error: str | None = None
    screenshot_path: str | None = None
    bili_url: str | None = None


class BiliVideoPublisher:
    upload_url = "https://member.bilibili.com/platform/upload/video/frame"

    @staticmethod
    def validate(video: YouTubeVideo) -> list[str]:
        tags = json.loads(video.tags_json)
        expected = ["COVER", video.song_name, settings.youtube_creator_name]
        if tags != expected or any(not tag or len(tag) > 20 or "," in tag for tag in tags):
            raise VideoFormError("标签必须依次为 COVER、歌曲名、有世華望，且每个标签不超过 20 字")
        if video.title != f"【{settings.youtube_creator_name}】{video.song_name}" or len(video.title) > 80:
            raise VideoFormError("投稿标题格式或长度不符合要求")
        if not video.description or len(video.description) > 2000:
            raise VideoFormError("完整简介为空或超过 B 站 2000 字上限")
        if re.search(r"https?://\S*(?:…|\.\.\.)", video.description):
            raise VideoFormError("简介仍包含缩略链接")
        if video.channel_id != settings.youtube_channel_id or video.source_url != f"https://www.youtube.com/watch?v={video.video_id}":
            raise VideoFormError("转载来源不符合配置的频道")
        if not settings.youtube_collection_name:
            raise VideoFormError("必须配置翻唱合集")
        return tags

    def publish(self, video: YouTubeVideo, before_submit=None) -> VideoPublishResult:
        from playwright.sync_api import sync_playwright

        clicked = False
        screenshot = Path(settings.bili_screenshot_dir) / f"youtube-{video.video_id}-{utcnow().strftime('%Y%m%d%H%M%S')}.png"
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        outcome = None
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=settings.bili_headless)
            page = None
            try:
                self.validate(video)
                if not video.video_path or not Path(video.video_path).is_file() or not video.cover_path or not Path(video.cover_path).is_file():
                    raise VideoFormError("待上传的视频或封面不存在")
                context = browser.new_context(storage_state=settings.bili_storage_state_path)
                page = context.new_page()
                page.set_default_timeout(15000)
                page.goto(self.upload_url, wait_until="domcontentloaded", timeout=45000)
                page.locator("input[type=file][accept*='.mp4']").first.wait_for(state="attached", timeout=30000)
                self._check_blocked(page)
                page.wait_for_timeout(3000)
                page.locator("input[type=file][accept*='.mp4']").first.set_input_files(str(Path(video.video_path).resolve()))
                page.get_by_placeholder("请输入稿件标题", exact=True).wait_for(timeout=45000)
                self.fill_fields(page, video)
                self.upload_cover(page, video.cover_path)
                self.wait_for_upload(page)
                self.verify_fields(page, video)
                self._check_blocked(page)
                if before_submit is not None and not before_submit():
                    raise VideoFormError("视频自动投稿已暂停，未点击投稿；确认后可重新入队")
                # No generic button guessing: one explicit final submit, never retried.
                clicked = True
                outcome = self.submit_once(page)
            except Exception as exc:
                reason = str(exc) if isinstance(exc, VideoFormError) else f"视频投稿流程异常：{type(exc).__name__}"
                outcome = VideoPublishResult("unknown" if clicked else "failed", reason)
            finally:
                if page is not None:
                    try:
                        page.screenshot(path=str(screenshot), full_page=True, timeout=5000)
                    except Exception:
                        pass
                try:
                    browser.close()
                except Exception:
                    pass  # Closing the browser must not discard a confirmed result.
        if screenshot.exists():
            outcome.screenshot_path = str(screenshot)
        return outcome

    def _check_blocked(self, page) -> None:
        host = urlsplit(page.url).hostname or ""
        if host != "member.bilibili.com":
            raise VideoFormError("B 站投稿页跳转，请检查登录态")
        # Limit text checks to validation messages. The description itself may contain
        # words like 登录 or 风险 and must not trigger a false alarm.
        notices = page.locator(".bcc-message, .bcc-toast, .geetest_panel, .bili-mini-login-wrapper, .login-panel")
        for index in range(notices.count()):
            notice = notices.nth(index)
            if notice.is_visible():
                text = notice.inner_text()
                if any(word in text for word in ["登录", "验证", "频繁", "失败", "风控", "风险"]):
                    raise VideoFormError("B 站出现登录、验证、频率或错误提示，请人工处理")

    def fill_fields(self, page, video: YouTubeVideo) -> None:
        tags = self.validate(video)
        page.get_by_placeholder("请输入稿件标题", exact=True).fill(video.title)
        statement = page.get_by_placeholder("请选择符合您视频内容的创作声明", exact=True)
        statement.click()
        page.locator(".bcc-select-option-list").get_by_text("内容为转载", exact=True).click()
        page.locator("input[placeholder^='转载视频请注明来源']").fill(video.source_url)
        category = page.locator(".video-human-type")
        category.locator(".select-controller").click()
        category.locator(".drop-list-v2-item[title='音乐']").click()
        page.wait_for_timeout(1500)
        tag_input = page.get_by_placeholder("按回车键Enter创建标签", exact=True).first
        tag_box = tag_input.locator("../..")
        for _ in range(12):
            close = tag_box.locator(".tag-pre-wrp .close")
            if not close.count():
                break
            close.first.click()
        if tag_box.locator(".tag-pre-wrp .label-item-v2-content").count():
            raise VideoFormError("无法清除推荐标签，停止投稿")
        for tag in tags:
            tag_input.fill(tag)
            tag_input.press("Enter")
            page.wait_for_timeout(800)
        description = page.locator(".desc-text-wrp .ql-editor").first
        description.fill(video.description)
        collection = page.locator(".video-season .season-select:visible")
        collection.locator(".season-enter").click()
        collection.locator(".season-item-title").first.wait_for(timeout=10000)
        matches = collection.locator(".season-item-title").filter(has_text=re.compile(r"^" + re.escape(settings.youtube_collection_name) + r"$"))
        if matches.count() != 1:
            raise VideoFormError(f"找不到唯一的「{settings.youtube_collection_name}」合集，停止投稿")
        matches.click()
        page.wait_for_timeout(500)
        self.verify_fields(page, video)

    def verify_fields(self, page, video: YouTubeVideo) -> None:
        tags = self.validate(video)
        if page.get_by_placeholder("请输入稿件标题", exact=True).input_value() != video.title:
            raise VideoFormError("投稿标题校验失败")
        if page.get_by_placeholder("请选择符合您视频内容的创作声明", exact=True).input_value() != "内容为转载":
            raise VideoFormError("创作声明不是内容为转载")
        if page.locator("input[placeholder^='转载视频请注明来源']").input_value() != video.source_url:
            raise VideoFormError("转载来源链接校验失败")
        if page.locator(".video-human-type .select-controller").inner_text().strip() != "音乐":
            raise VideoFormError("音乐分区未选中")
        actual_tags = page.get_by_placeholder("按回车键Enter创建标签", exact=True).first.locator("../..").locator(".tag-pre-wrp .label-item-v2-content").all_text_contents()
        if [tag.strip() for tag in actual_tags] != tags:
            raise VideoFormError("标签校验失败，必须恰好为 COVER、歌曲名、有世華望")
        actual_description = self.description_text(page).replace("\r\n", "\n").rstrip("\n")
        if actual_description != video.description.replace("\r\n", "\n").rstrip("\n"):
            raise VideoFormError("简介未完整写入；停止投稿以避免丢失文字或链接")
        if page.locator(".video-season .season-enter:visible").inner_text().strip() != settings.youtube_collection_name:
            raise VideoFormError("翻唱合集未选中")

    @staticmethod
    def description_text(page) -> str:
        # innerText inserts two line breaks between Quill paragraphs. Read actual
        # paragraph text so blank lines and full URLs can be compared exactly.
        return page.locator(".desc-text-wrp .ql-editor").first.evaluate("""editor => {
            const read = node => {
                if (node.nodeType === Node.TEXT_NODE) return node.textContent;
                if (node.nodeName === 'BR') return '\\n';
                return Array.from(node.childNodes).map(read).join('');
            };
            return Array.from(editor.childNodes).map(node => {
                if (node.nodeName === 'P' && node.childNodes.length === 1 && node.firstChild.nodeName === 'BR') return '';
                return read(node);
            }).join('\\n');
        }""")

    def upload_cover(self, page, cover_path: str) -> None:
        page.locator(".cover").get_by_text("添加封面", exact=True).first.click()
        editor = page.locator(".cover-editor")
        editor.locator(".cover-upload input[type=file]").set_input_files(str(Path(cover_path).resolve()))
        page.wait_for_timeout(2000)
        # Wait for local image decoding/cropping before completing the cover dialog.
        editor.locator("canvas").first.wait_for(state="attached", timeout=15000)
        editor.get_by_text("完成", exact=True).click()
        editor.wait_for(state="hidden", timeout=30000)
        if page.locator(".cover .cover-empty:visible").count():
            raise VideoFormError("封面上传后仍为空，停止投稿")

    def wait_for_upload(self, page) -> None:
        deadline = time.monotonic() + settings.youtube_upload_timeout_seconds
        while time.monotonic() < deadline:
            self._check_blocked(page)
            statuses = page.locator(".task .task-status").all_text_contents()
            if any("失败" in status for status in statuses):
                raise VideoFormError("视频文件上传失败")
            if len(statuses) == 1 and re.search(r"上传完成|上传成功", statuses[0]):
                return
            page.wait_for_timeout(1000)
        raise VideoFormError("等待视频上传完成超时，未点击投稿")

    def submit_once(self, page) -> VideoPublishResult:
        responses = []

        def capture(response):
            parts = urlsplit(response.url)
            # Observe website feedback only; never call or replay its write APIs.
            if response.request.method == "POST" and parts.hostname in {"member.bilibili.com", "api.bilibili.com"} and re.search(r"/x/vu/(?:web/)?add(?:/|$)", parts.path):
                try:
                    responses.append(response.json())
                except Exception:
                    pass

        page.on("response", capture)
        page.locator(".submit-add").filter(has_text=re.compile(r"^立即投稿$")).click()
        for _ in range(90):
            page.wait_for_timeout(1000)
            for response in responses:
                code = response.get("code")
                if code == 0:
                    data = response.get("data") or {}
                    bvid = data.get("bvid", "")
                    link = f"https://www.bilibili.com/video/{bvid}" if re.fullmatch(r"BV[A-Za-z0-9]{10}", bvid) else None
                    return VideoPublishResult("submitted", bili_url=link)
                if isinstance(code, int):
                    return VideoPublishResult("failed", f"B 站明确拒绝投稿（错误码 {code}），已暂停视频自动投稿")
            for label in ["投稿成功", "稿件投递成功"]:
                if page.get_by_text(label, exact=True).first.is_visible():
                    return VideoPublishResult("submitted")
            self._check_blocked(page)
        return VideoPublishResult("unknown", "已点击投稿，但没有确认提交结果；请先核对 B 站稿件管理，禁止自动重复投稿")
