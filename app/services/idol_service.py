from datetime import datetime

from sqlmodel import Session, select

from app.db.models import Idol


class IdolService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def list(self, enabled_only: bool = False) -> list[Idol]:
        statement = select(Idol).order_by(Idol.id.desc())
        if enabled_only:
            statement = select(Idol).where(Idol.enabled == True).order_by(Idol.id.desc())  # noqa: E712
        return list(self.session.exec(statement))

    def create(self, name: str, x_username: str, enabled: bool = True) -> Idol:
        idol = Idol(name=name.strip(), x_username=x_username.strip().lstrip("@"), enabled=enabled)
        self.session.add(idol)
        self.session.commit()
        self.session.refresh(idol)
        return idol

    def update(self, idol_id: int, **values: object) -> Idol | None:
        idol = self.session.get(Idol, idol_id)
        if idol is None:
            return None
        for key, value in values.items():
            if hasattr(idol, key) and value is not None:
                setattr(idol, key, value)
        idol.updated_at = datetime.utcnow()
        self.session.add(idol)
        self.session.commit()
        self.session.refresh(idol)
        return idol

    def delete(self, idol_id: int) -> bool:
        idol = self.session.get(Idol, idol_id)
        if idol is None:
            return False
        self.session.delete(idol)
        self.session.commit()
        return True
