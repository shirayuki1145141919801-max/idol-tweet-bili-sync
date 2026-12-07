from dataclasses import dataclass
from typing import Any


@dataclass
class SourceTweet:
    tweet_id: str
    text: str
    url: str
    lang: str | None = None
    media: list[dict[str, Any]] | None = None
    is_reply: bool = False
    is_retweet: bool = False
    is_quote: bool = False
    raw: dict[str, Any] | None = None


class SourceProvider:
    async def login(self) -> None:
        raise NotImplementedError

    async def get_user_tweets(self, username: str, limit: int = 20) -> list[SourceTweet]:
        raise NotImplementedError
