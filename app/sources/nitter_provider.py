from app.sources.base import SourceProvider, SourceTweet


class NitterProvider(SourceProvider):
    async def login(self) -> None:
        return None

    async def get_user_tweets(self, username: str, limit: int = 20) -> list[SourceTweet]:
        raise NotImplementedError("NitterProvider is reserved for a future version.")
