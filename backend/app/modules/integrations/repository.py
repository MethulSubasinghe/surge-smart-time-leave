from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.integrations.models import OrgWorktoolConnection, UserCalendarConnection


class IntegrationsRepository:
    """Data-access layer strictly scoped to integrations-owned tables."""

    def list_connections(self, db: Session) -> list[OrgWorktoolConnection]:
        stmt = select(OrgWorktoolConnection).order_by(OrgWorktoolConnection.provider.asc())
        return list(db.scalars(stmt).all())

    def get_by_provider(self, db: Session, provider: str) -> OrgWorktoolConnection | None:
        return db.scalar(
            select(OrgWorktoolConnection).where(OrgWorktoolConnection.provider == provider)
        )

    def list_user_calendars(self, db: Session, user_id: str) -> list[UserCalendarConnection]:
        stmt = (
            select(UserCalendarConnection)
            .where(UserCalendarConnection.user_id == user_id)
            .order_by(UserCalendarConnection.provider.asc())
        )
        return list(db.scalars(stmt).all())

    def get_user_calendar(
        self, db: Session, user_id: str, provider: str
    ) -> UserCalendarConnection | None:
        return db.scalar(
            select(UserCalendarConnection).where(
                UserCalendarConnection.user_id == user_id,
                UserCalendarConnection.provider == provider,
            )
        )


integrations_repo = IntegrationsRepository()
