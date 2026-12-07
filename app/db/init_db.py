import logging

from sqlalchemy import inspect, text
from sqlmodel import Session, SQLModel, select

from app.core.config import settings
from app.db.models import Setting, utcnow
from app.db.session import engine

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS = {
    "youtube_enabled": str(settings.youtube_enabled).lower(),
    "youtube_auto_publish_enabled": str(settings.youtube_auto_publish_enabled).lower(),
    "auto_publish_enabled": str(settings.auto_publish_enabled).lower(),
    "publish_delay_minutes": str(settings.publish_delay_minutes),
    "max_auto_posts_per_day": str(settings.max_auto_posts_per_day),
    "auto_publish_risk_threshold": str(settings.auto_publish_risk_threshold),
    "max_retry_count": str(settings.max_retry_count),
    "image_card_publish_enabled": str(settings.image_card_publish_enabled).lower(),
    "original_media_publish_enabled": str(settings.original_media_publish_enabled).lower(),
    "media_auto_publish_enabled": str(settings.media_auto_publish_enabled).lower(),
    "quote_auto_publish_enabled": str(settings.quote_auto_publish_enabled).lower(),
    "reply_auto_publish_enabled": str(settings.reply_auto_publish_enabled).lower(),
    "retweet_auto_publish_enabled": str(settings.retweet_auto_publish_enabled).lower(),
}


def init_db() -> None:
    settings.ensure_runtime_dirs()
    SQLModel.metadata.create_all(engine)
    _run_lightweight_migrations()
    with Session(engine) as session:
        for key, value in DEFAULT_SETTINGS.items():
            existing = session.exec(select(Setting).where(Setting.key == key)).first()
            if existing is None:
                session.add(Setting(key=key, value=value, updated_at=utcnow()))
        session.commit()
    logger.info("数据库初始化完成")


def _run_lightweight_migrations() -> None:
    inspector = inspect(engine)
    if "idol" not in inspector.get_table_names():
        return
    idol_columns = {column["name"] for column in inspector.get_columns("idol")}
    with engine.begin() as connection:
        if "avatar_url" not in idol_columns:
            connection.execute(text("ALTER TABLE idol ADD COLUMN avatar_url VARCHAR"))
