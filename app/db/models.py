from datetime import datetime

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.utcnow()


class Idol(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    x_username: str = Field(index=True, unique=True)
    avatar_url: str | None = None
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Tweet(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    tweet_id: str = Field(index=True, unique=True)
    idol_id: int = Field(foreign_key="idol.id", index=True)
    original_text: str
    translated_text: str | None = None
    tweet_url: str
    lang: str | None = None
    raw_json: str | None = None
    media_json: str | None = None
    is_reply: bool = False
    is_retweet: bool = False
    is_quote: bool = False
    translation_uncertain: bool = False
    status: str = Field(default="fetched", index=True)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PublishJob(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    tweet_id: str = Field(index=True)
    tweet_db_id: int = Field(foreign_key="tweet.id", index=True)
    content: str
    risk_score: int = 0
    risk_reasons: str | None = None
    status: str = Field(default="queued", index=True)
    scheduled_at: datetime | None = Field(default=None, index=True)
    published_at: datetime | None = None
    fail_reason: str | None = None
    screenshot_path: str | None = None
    retry_count: int = 0
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Setting(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    key: str = Field(index=True, unique=True)
    value: str
    updated_at: datetime = Field(default_factory=utcnow)


class YouTubeMonitor(SQLModel, table=True):
    channel_id: str = Field(primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)


class YouTubeVideo(SQLModel, table=True):
    video_id: str = Field(primary_key=True)
    channel_id: str = Field(index=True)
    source_url: str
    source_title: str = ""
    song_name: str = ""
    title: str = ""
    description: str = ""
    tags_json: str = "[]"
    thumbnail_url: str = ""
    published_at: datetime | None = None
    status: str = Field(default="pending", index=True)
    scheduled_at: datetime | None = None
    fail_reason: str | None = None
    video_path: str | None = None
    cover_path: str | None = None
    screenshot_path: str | None = None
    bili_url: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
