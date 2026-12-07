from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    database_url: str = "sqlite:///./data/app.db"
    admin_auth_enabled: bool = False
    admin_username: str = "admin"
    admin_password: str = ""

    x_source_provider: str = "twikit"
    x_poll_interval_seconds: int = 600
    x_username: str = ""
    x_email: str = ""
    x_password: str = ""
    x_cookies_path: str = "./storage/x-cookies.json"
    x_playwright_storage_state_path: str = "./storage/x-auth.json"
    x_playwright_headless: bool = False

    translation_provider: str = "openai"
    translation_enabled: bool = True
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = "gpt-4.1-mini"

    bili_headless: bool = False
    bili_storage_state_path: str = "./storage/bili-auth.json"
    bili_screenshot_dir: str = "./screenshots"
    bili_dynamic_url: str = "https://t.bilibili.com"

    youtube_enabled: bool = False
    youtube_auto_publish_enabled: bool = False
    youtube_channel_id: str = "UCGvqjigtg9uGXHwqT27wS9A"
    youtube_poll_interval_seconds: int = 600
    youtube_creator_name: str = "有世華望"
    youtube_collection_name: str = "翻唱"
    youtube_storage_dir: str = "./storage/youtube"
    youtube_cookies_path: str = ""
    youtube_ytdlp_binary: str = ""
    youtube_publish_delay_minutes: int = 20
    youtube_max_video_mb: int = 1024
    youtube_upload_timeout_seconds: int = 1800
    youtube_keep_downloads: bool = False

    auto_publish_enabled: bool = False
    publish_delay_minutes: int = 20
    publish_interval_seconds: int = 60
    max_auto_posts_per_day: int = 5
    auto_publish_risk_threshold: int = 30
    max_retry_count: int = 2
    image_card_publish_enabled: bool = False
    original_media_publish_enabled: bool = False

    media_auto_publish_enabled: bool = False
    quote_auto_publish_enabled: bool = False
    reply_auto_publish_enabled: bool = False
    retweet_auto_publish_enabled: bool = False

    notify_provider: str = "console"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    qq_bot_app_id: str = ""
    qq_bot_client_secret: str = ""
    qq_notify_openid: str = ""
    qq_notify_additional_openids: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def ensure_runtime_dirs(self) -> None:
        Path("data").mkdir(parents=True, exist_ok=True)
        Path("storage").mkdir(parents=True, exist_ok=True)
        Path("storage/cards").mkdir(parents=True, exist_ok=True)
        Path("storage/original_media").mkdir(parents=True, exist_ok=True)
        Path(self.bili_screenshot_dir).mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_runtime_dirs()
    return settings


settings = get_settings()
