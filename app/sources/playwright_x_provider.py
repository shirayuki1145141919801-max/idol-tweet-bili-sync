import asyncio
import logging
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.config import settings
from app.sources.base import SourceProvider, SourceTweet

logger = logging.getLogger(__name__)


class PlaywrightXLoginError(RuntimeError):
    pass


class PlaywrightXFetchError(RuntimeError):
    pass


class PlaywrightXProvider(SourceProvider):
    async def login(self) -> None:
        storage_state = Path(settings.x_playwright_storage_state_path)
        if not storage_state.exists():
            raise PlaywrightXLoginError(
                f"X 浏览器登录态不存在，请先运行 scripts/x_login.py: {storage_state}"
            )

    async def get_user_tweets(self, username: str, limit: int = 20) -> list[SourceTweet]:
        await self.login()
        return await asyncio.to_thread(self._get_user_tweets_in_thread, username, limit)

    def _get_user_tweets_in_thread(self, username: str, limit: int) -> list[SourceTweet]:
        loop_factory = getattr(asyncio, "ProactorEventLoop", None) if sys.platform.startswith("win") else None
        loop = loop_factory() if loop_factory else asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(self._get_user_tweets_async(username, limit))
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            asyncio.set_event_loop(None)
            loop.close()

    async def _get_user_tweets_async(self, username: str, limit: int = 20) -> list[SourceTweet]:
        try:
            from playwright.async_api import async_playwright
        except Exception as exc:  # pragma: no cover
            raise PlaywrightXFetchError("Playwright 不可用，请先安装依赖并执行 playwright install chromium") from exc

        storage_state = Path(settings.x_playwright_storage_state_path)
        tweets: list[SourceTweet] = []
        seen_ids: set[str] = set()
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=settings.x_playwright_headless)
                context = await browser.new_context(
                    storage_state=str(storage_state),
                    locale="ja-JP",
                    extra_http_headers={"Accept-Language": "ja-JP,ja;q=0.9,en-US;q=0.5,en;q=0.3"},
                )
                page = await context.new_page()
                await page.goto(f"https://x.com/{username}?lang=ja", wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(5000)

                abnormal = await self._detect_abnormal(page)
                if abnormal:
                    await browser.close()
                    raise PlaywrightXFetchError(abnormal)

                await self._collect_tweets_while_scrolling(context, page, username, limit, tweets, seen_ids)
                await browser.close()
        except PlaywrightXFetchError:
            raise
        except Exception as exc:
            raise PlaywrightXFetchError(f"Playwright X 抓取失败：{type(exc).__name__}") from exc

        logger.info("Playwright X 抓取 @%s 推文 %s 条", username, len(tweets))
        return tweets

    async def _collect_tweets_while_scrolling(
        self,
        context: Any,
        page: Any,
        username: str,
        limit: int,
        tweets: list[SourceTweet],
        seen_ids: set[str],
    ) -> None:
        # X uses virtual scrolling, so collect visible tweets before each scroll.
        for _ in range(5):
            await self._show_original_posts(page)
            await self._collect_visible_tweets(context, page, username, limit, tweets, seen_ids)
            if len(tweets) >= limit:
                return
            await page.mouse.wheel(0, 1400)
            await page.wait_for_timeout(1800)
        await self._show_original_posts(page)
        await self._collect_visible_tweets(context, page, username, limit, tweets, seen_ids)

    async def _collect_visible_tweets(
        self,
        context: Any,
        page: Any,
        username: str,
        limit: int,
        tweets: list[SourceTweet],
        seen_ids: set[str],
    ) -> None:
        articles = page.locator("article[data-testid='tweet']")
        count = await articles.count()
        for index in range(count):
            tweet = await self._article_to_source_tweet(context, articles.nth(index), username)
            if tweet is None or tweet.tweet_id in seen_ids:
                continue
            tweets.append(tweet)
            seen_ids.add(tweet.tweet_id)
            if len(tweets) >= limit:
                return

    async def _show_original_posts(self, page: Any) -> None:
        labels = [
            "Show original",
            "Show original post",
            "View original",
            "See original",
            "原文を表示",
            "元のポストを表示",
            "元のツイートを表示",
            "原文を見る",
            "显示原文",
            "查看原文",
        ]
        for _ in range(3):
            clicked = 0
            for label in labels:
                locator = page.get_by_text(label, exact=False)
                try:
                    count = await locator.count()
                except Exception:
                    continue
                for index in range(min(count, 20)):
                    item = locator.nth(index)
                    try:
                        if await item.is_visible(timeout=500):
                            await item.click(timeout=1000)
                            clicked += 1
                            await page.wait_for_timeout(500)
                    except Exception:
                        continue
            if clicked == 0:
                return

    async def _detect_abnormal(self, page: Any) -> str | None:
        text = ""
        try:
            text = await page.locator("body").inner_text(timeout=5000)
        except Exception:
            return None
        for keyword in ["登录", "Log in", "Sign in", "验证码", "验证", "Verify", "suspicious"]:
            if keyword in text:
                return f"X 页面出现登录或验证提示：{keyword}。请重新运行 scripts/x_login.py 手动登录。"
        return None

    async def _article_to_source_tweet(self, context: Any, article: Any, username: str) -> SourceTweet | None:
        url = await self._extract_status_url(article)
        if not url:
            return None
        tweet_id_match = re.search(r"/status/(\d+)", url)
        if not tweet_id_match:
            return None
        tweet_id = tweet_id_match.group(1)

        await self._show_original_in_article(article)

        text_locator = article.locator("[data-testid='tweetText']").first
        try:
            text = await text_locator.inner_text(timeout=3000)
        except Exception:
            text = ""

        article_text = ""
        try:
            article_text = await article.inner_text(timeout=3000)
        except Exception:
            pass

        media = await self._extract_media(article)
        avatar_url = await self._extract_avatar_url(article)
        external_links = await self._extract_external_links(article)
        if not external_links and self._article_text_mentions_external_card(article_text):
            external_links = await self._extract_detail_external_links(context, tweet_id, url)
        return SourceTweet(
            tweet_id=tweet_id,
            text=text.strip(),
            url=url,
            media=media,
            is_reply=self._looks_like_reply(article_text),
            is_retweet=self._looks_like_retweet(article_text),
            is_quote=await self._looks_like_quote(article),
            raw={
                "source": "playwright_x",
                "article_text": article_text[:1000],
                "avatar_url": avatar_url,
                "external_links": external_links,
            },
        )

    async def _show_original_in_article(self, article: Any) -> None:
        labels = [
            "Show original",
            "Show original post",
            "View original",
            "See original",
            "原文を表示",
            "元のポストを表示",
            "元のツイートを表示",
            "原文を見る",
            "显示原文",
            "查看原文",
        ]
        for label in labels:
            locator = article.get_by_text(label, exact=False)
            try:
                count = await locator.count()
            except Exception:
                continue
            for index in range(min(count, 3)):
                item = locator.nth(index)
                try:
                    if await item.is_visible(timeout=500):
                        await item.click(timeout=2000)
                        await asyncio.sleep(1)
                        return
                except Exception:
                    continue

    async def _extract_status_url(self, article: Any) -> str | None:
        links = article.locator("a[href*='/status/']")
        count = await links.count()
        for index in range(count):
            href = await links.nth(index).get_attribute("href")
            if not href or "/analytics" in href or "/photo/" in href:
                continue
            if href.startswith("http"):
                return href
            return f"https://x.com{href}"
        return None

    async def _extract_external_links(self, article: Any) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        links = article.locator("a[href]")
        count = await links.count()
        for index in range(count):
            link = links.nth(index)
            href = await link.get_attribute("href")
            if not href:
                continue
            url = self._normalize_external_url(href)
            if not url:
                continue
            label = ""
            try:
                label = (await link.inner_text(timeout=500)).strip()
            except Exception:
                pass
            url = self._expand_short_url(url, label)
            if not url or url in seen:
                continue
            seen.add(url)
            result.append({"url": url, "label": label or self._link_label(url)})
        return result

    async def _extract_avatar_url(self, article: Any) -> str | None:
        images = article.locator("a[href] img[src*='profile_images']")
        try:
            count = await images.count()
        except Exception:
            return None
        for index in range(count):
            try:
                src = await images.nth(index).get_attribute("src")
            except Exception:
                continue
            if src and src.startswith("http") and "default_profile" not in src:
                return src
        return None

    async def _extract_detail_external_links(self, context: Any, tweet_id: str, tweet_url: str) -> list[dict[str, str]]:
        urls: set[str] = set()

        def collect_from_tweet(value: Any) -> None:
            if isinstance(value, dict):
                maybe_id = value.get("rest_id") or value.get("id_str") or value.get("id")
                if str(maybe_id) == tweet_id:
                    self._collect_external_urls(value, urls)
                for item in value.values():
                    collect_from_tweet(item)
            elif isinstance(value, list):
                for item in value:
                    collect_from_tweet(item)

        page = await context.new_page()

        async def on_response(response: Any) -> None:
            if "graphql" not in response.url and "TweetDetail" not in response.url:
                return
            try:
                data = await response.json()
            except Exception:
                return
            collect_from_tweet(data)

        page.on("response", on_response)
        try:
            await page.goto(f"{tweet_url}?lang=ja", wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(5000)
        finally:
            await page.close()

        return self._external_urls_to_links(urls)

    def _collect_external_urls(self, value: Any, urls: set[str]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"expanded_url", "url", "vanity_url", "card_url", "string_value"} and isinstance(item, str):
                    normalized = self._normalize_external_url(item)
                    if normalized:
                        urls.add(normalized)
                self._collect_external_urls(item, urls)
        elif isinstance(value, list):
            for item in value:
                self._collect_external_urls(item, urls)

    def _external_urls_to_links(self, urls: set[str]) -> list[dict[str, str]]:
        video_urls = [url for url in urls if self._is_video_url(url)]
        candidates = video_urls or [url for url in urls if url.startswith("https://t.co/")]
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for url in sorted(candidates):
            normalized = self._canonical_video_url(url)
            if normalized in seen:
                continue
            seen.add(normalized)
            result.append({"url": normalized, "label": self._link_label(normalized)})
        return result

    def _normalize_external_url(self, href: str) -> str | None:
        if href.startswith("www."):
            href = f"https://{href}"
        if href.startswith("/") or not href.startswith(("http://", "https://")):
            return None
        if re.match(r"https?://(x|twitter)\.com/", href):
            return None
        if href in {"http://youtube.com/", "https://youtube.com/", "https://www.youtube.com/", "http://www.youtube.com/"}:
            return None
        return href

    def _expand_short_url(self, url: str, label: str) -> str:
        if "://t.co/" not in url:
            return url
        compact_label = re.sub(r"\s+", "", label).strip().rstrip("…").rstrip(".")
        if compact_label.startswith(("http://", "https://")) and "://t.co/" not in compact_label:
            return compact_label
        if compact_label.startswith("www."):
            return f"https://{compact_label}"
        if compact_label.startswith(("youtube.com/", "youtu.be/", "nicovideo.jp/", "twitch.tv/")):
            return f"https://{compact_label}"
        return url

    def _link_label(self, url: str) -> str:
        if "youtu.be" in url or "youtube.com" in url:
            return "YouTube"
        return url

    def _is_video_url(self, url: str) -> bool:
        return bool(
            re.match(r"https?://youtu\.be/[^/?#]+", url)
            or re.match(r"https?://(www\.)?youtube\.com/watch\?", url)
            or re.match(r"https?://(www\.)?youtube\.com/embed/[^/?#]+", url)
        )

    def _canonical_video_url(self, url: str) -> str:
        match = re.match(r"https?://youtu\.be/([^/?#]+)", url)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
        match = re.match(r"https?://(www\.)?youtube\.com/embed/([^/?#]+)", url)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(2)}"
        return url

    def _article_text_mentions_external_card(self, text: str) -> bool:
        lowered = text.lower()
        return any(marker in lowered for marker in ["youtube.com", "youtu.be", "nicovideo.jp", "twitch.tv"])

    async def _extract_media(self, article: Any) -> list[dict[str, Any]]:
        media: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        try:
            images = article.locator("[data-testid='tweetPhoto'] img[src], img[src*='pbs.twimg.com/media/']")
            image_count = await images.count()
            for index in range(image_count):
                src = await images.nth(index).get_attribute("src")
                url = self._normalize_tweet_media_url(src or "")
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                media.append({"type": "photo", "url": url})
            videos = await article.locator("video").count()
            for _ in range(videos):
                media.append({"type": "video"})
        except Exception:
            return media
        return media

    def _normalize_tweet_media_url(self, src: str) -> str | None:
        if not src.startswith(("http://", "https://")):
            return None
        if "pbs.twimg.com/media/" not in src:
            return None
        parts = urlsplit(src)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        if "name" in query:
            query["name"] = "orig"
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))

    async def _looks_like_quote(self, article: Any) -> bool:
        try:
            return await article.locator("div[role='link'] article").count() > 0
        except Exception:
            return False

    def _looks_like_reply(self, text: str) -> bool:
        markers = ["Replying to", "回复给", "返信先", "返信中"]
        return any(marker in text for marker in markers)

    def _looks_like_retweet(self, text: str) -> bool:
        markers = ["Reposted", "retweeted", "转推了", "リポスト"]
        return any(marker in text for marker in markers)
