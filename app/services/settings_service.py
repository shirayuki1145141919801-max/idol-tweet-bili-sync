from datetime import datetime

from sqlmodel import Session, select

from app.core.config import settings
from app.db.models import Setting


class SettingsService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def all(self) -> dict[str, str]:
        rows = self.session.exec(select(Setting)).all()
        return {row.key: row.value for row in rows}

    def get(self, key: str, default: str | None = None) -> str | None:
        row = self.session.exec(select(Setting).where(Setting.key == key)).first()
        return row.value if row else default

    def set(self, key: str, value: str) -> Setting:
        row = self.session.exec(select(Setting).where(Setting.key == key)).first()
        if row is None:
            row = Setting(key=key, value=value)
        else:
            row.value = value
            row.updated_at = datetime.utcnow()
        self.session.add(row)
        self.session.commit()
        self.session.refresh(row)
        return row

    def get_bool(self, key: str, default: bool) -> bool:
        value = self.get(key, str(default).lower())
        return str(value).lower() in {"1", "true", "yes", "on"}

    def get_int(self, key: str, default: int) -> int:
        value = self.get(key, str(default))
        try:
            return int(str(value))
        except ValueError:
            return default

    def auto_publish_enabled(self) -> bool:
        return self.get_bool("auto_publish_enabled", settings.auto_publish_enabled)
