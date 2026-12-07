import hashlib
import json
import mimetypes
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.core.config import settings
from app.db.models import Tweet


class OriginalMediaService:
    def __init__(self, output_dir: str = "./storage/original_media") -> None:
        self.output_dir = Path(output_dir)

    def photo_media_items(self, tweet: Tweet) -> list[dict[str, str]]:
        if not tweet.media_json:
            return []
        try:
            media = json.loads(tweet.media_json)
        except json.JSONDecodeError:
            return []
        if not isinstance(media, list):
            return []

        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in media:
            if not isinstance(item, dict) or item.get("type") != "photo":
                continue
            url = str(item.get("url") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            result.append({"url": url})
        return result

    def has_photo_without_url(self, tweet: Tweet) -> bool:
        if not tweet.media_json:
            return False
        try:
            media = json.loads(tweet.media_json)
        except json.JSONDecodeError:
            return False
        if not isinstance(media, list):
            return False
        return any(
            isinstance(item, dict) and item.get("type") == "photo" and not item.get("url")
            for item in media
        )

    def backfill_photo_urls(self, tweet: Tweet) -> list[dict[str, str]]:
        urls = self.fetch_photo_urls(tweet.tweet_url, tweet.tweet_id)
        items = [{"type": "photo", "url": url} for url in urls]
        if items:
            tweet.media_json = json.dumps(items, ensure_ascii=False)
        return items

    def fetch_photo_urls(self, tweet_url: str, tweet_id: str) -> list[str]:
        from playwright.sync_api import sync_playwright

        storage_state = Path(settings.x_playwright_storage_state_path)
        if not storage_state.exists():
            raise RuntimeError(f"X 登录态不存在，请先运行 scripts/x_login.py: {storage_state}")

        urls: list[str] = []
        seen: set[str] = set()
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=settings.x_playwright_headless)
            context = browser.new_context(
                storage_state=str(storage_state),
                locale="ja-JP",
                extra_http_headers={"Accept-Language": "ja-JP,ja;q=0.9,en-US;q=0.5,en;q=0.3"},
            )
            page = context.new_page()
            page.goto(f"{tweet_url}?lang=ja", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(6000)
            articles = page.locator("article[data-testid='tweet']")
            target_article = articles.first
            article_count = articles.count()
            for index in range(article_count):
                article = articles.nth(index)
                status_links = article.locator(f"a[href*='/status/{tweet_id}']")
                if status_links.count() > 0:
                    target_article = article
                    break
            images = target_article.locator("[data-testid='tweetPhoto'] img[src], img[src*='pbs.twimg.com/media/']")
            count = images.count()
            for index in range(count):
                src = images.nth(index).get_attribute("src")
                url = self.normalize_media_url(src or "")
                if not url or url in seen:
                    continue
                seen.add(url)
                urls.append(url)
            browser.close()
        return urls

    def download_photo_media(self, tweet: Tweet, limit: int = 8) -> list[Path]:
        items = self.photo_media_items(tweet)[:limit]
        if not items:
            return []
        target_dir = self.output_dir / tweet.tweet_id
        target_dir.mkdir(parents=True, exist_ok=True)

        paths: list[Path] = []
        with httpx.Client(timeout=45.0, follow_redirects=True) as client:
            for index, item in enumerate(items, start=1):
                url = item["url"]
                response = client.get(url)
                response.raise_for_status()
                ext = self._extension_for(url, response.headers.get("content-type", ""))
                digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
                path = target_dir / f"{index:02d}-{digest}{ext}"
                path.write_bytes(response.content)
                paths.append(path)
        return paths

    def _extension_for(self, url: str, content_type: str) -> str:
        query = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
        fmt = (query.get("format") or "").lower()
        if fmt in {"jpg", "jpeg", "png", "webp"}:
            return ".jpg" if fmt == "jpeg" else f".{fmt}"
        guessed = mimetypes.guess_extension(content_type.split(";")[0].strip())
        if guessed:
            return ".jpg" if guessed == ".jpe" else guessed
        suffix = Path(urlsplit(url).path).suffix.lower()
        if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
            return suffix
        return ".jpg"

    def normalize_media_url(self, src: str) -> str | None:
        if not src.startswith(("http://", "https://")):
            return None
        if "pbs.twimg.com/media/" not in src:
            return None
        parts = urlsplit(src)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["name"] = "orig"
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
