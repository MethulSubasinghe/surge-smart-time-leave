from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.integrations.models import OrgWorktoolConnection


class IntegrationsRepository:
    """Data-access layer strictly scoped to integrations-owned tables."""

    def list_connections(self, db: Session) -> list[OrgWorktoolConnection]:
        stmt = select(OrgWorktoolConnection).order_by(OrgWorktoolConnection.provider.asc())
        return list(db.scalars(stmt).all())

    def get_by_provider(self, db: Session, provider: str) -> OrgWorktoolConnection | None:
        return db.scalar(
            select(OrgWorktoolConnection).where(OrgWorktoolConnection.provider == provider)
        )


integrations_repo = IntegrationsRepository()
