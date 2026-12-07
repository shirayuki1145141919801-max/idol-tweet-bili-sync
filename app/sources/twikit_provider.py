import inspect
import json
import logging
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.sources.base import SourceProvider, SourceTweet

logger = logging.getLogger(__name__)


class SourceLoginError(RuntimeError):
    pass


class SourceFetchError(RuntimeError):
    pass


class TwikitProvider(SourceProvider):
    def __init__(self) -> None:
        try:
            from twikit import Client
        except Exception as exc:  # pragma: no cover - depends on optional install
            raise SourceLoginError("twikit 未安装或无法导入，请先安装 requirements.txt") from exc
        self.client = Client("en-US")
        self.cookies_path = Path(settings.x_cookies_path)
        self._logged_in = False

    async def _maybe_await(self, value: Any) -> Any:
        if inspect.isawaitable(value):
            return await value
        return value

    async def login(self) -> None:
        if self._logged_in:
            return
        self.cookies_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.cookies_path.exists():
                await self._maybe_await(self.client.load_cookies(str(self.cookies_path)))
                self._logged_in = True
                logger.info("Twikit 已加载本地登录态")
                return

            if not settings.x_username or not settings.x_password:
                raise SourceLoginError("未配置 X_USERNAME/X_PASSWORD，且没有可用 cookies")

            login_kwargs = {"auth_info_1": settings.x_username, "password": settings.x_password}
            if settings.x_email:
                login_kwargs["auth_info_2"] = settings.x_email
            await self._maybe_await(self.client.login(**login_kwargs))
            await self._maybe_await(self.client.save_cookies(str(self.cookies_path)))
            self._logged_in = True
            logger.info("Twikit 登录成功并保存登录态")
        except SourceLoginError:
            raise
        except Exception as exc:
            message = str(exc)
            if any(word in message.lower() for word in ["captcha", "verification", "challenge"]):
                raise SourceLoginError("X/Twitter 要求验证，已停止抓取，不尝试绕过") from exc
            raise SourceLoginError(f"Twikit 登录失败：{type(exc).__name__}") from exc

    async def get_user_tweets(self, username: str, limit: int = 20) -> list[SourceTweet]:
        await self.login()
        try:
            user = await self._maybe_await(self.client.get_user_by_screen_name(username))
            tweets = await self._maybe_await(user.get_tweets("Tweets", count=limit))
            result: list[SourceTweet] = []
            for item in list(tweets)[:limit]:
                result.append(self._to_source_tweet(item, username))
            logger.info("抓取 @%s 推文 %s 条", username, len(result))
            return result
        except Exception as exc:
            message = str(exc)
            if any(word in message.lower() for word in ["captcha", "verification", "challenge"]):
                raise SourceFetchError("X/Twitter 要求验证，已停止抓取，不尝试绕过") from exc
            raise SourceFetchError(f"抓取 @{username} 推文失败：{type(exc).__name__}") from exc

    def _to_source_tweet(self, item: Any, username: str) -> SourceTweet:
        tweet_id = str(getattr(item, "id", "") or getattr(item, "tweet_id", ""))
        text = getattr(item, "full_text", None) or getattr(item, "text", "") or ""
        url = getattr(item, "url", None) or f"https://twitter.com/{username}/status/{tweet_id}"
        lang = getattr(item, "lang", None)
        media = self._extract_media(item)
        is_reply = bool(getattr(item, "reply_to", None) or getattr(item, "in_reply_to", None))
        is_retweet = bool(getattr(item, "retweeted_tweet", None) or getattr(item, "is_retweet", False))
        is_quote = bool(getattr(item, "quote", None) or getattr(item, "quoted_tweet", None) or getattr(item, "is_quote_status", False))
        raw = self._safe_raw(item)
        return SourceTweet(
            tweet_id=tweet_id,
            text=text,
            url=url,
            lang=lang,
            media=media,
            is_reply=is_reply,
            is_retweet=is_retweet,
            is_quote=is_quote,
            raw=raw,
        )

    def _extract_media(self, item: Any) -> list[dict[str, Any]]:
        media_items = getattr(item, "media", None) or []
        normalized: list[dict[str, Any]] = []
        for media in media_items:
            normalized.append(
                {
                    "type": getattr(media, "type", None) or getattr(media, "media_type", None),
                    "url": getattr(media, "url", None) or getattr(media, "media_url_https", None),
                }
            )
        return normalized

    def _safe_raw(self, item: Any) -> dict[str, Any]:
        data = getattr(item, "__dict__", {})
        try:
            json.dumps(data, ensure_ascii=False, default=str)
            return data
        except Exception:
            return {"repr": repr(item)}
