import uuid
from datetime import date, datetime, timezone
from enum import Enum

from sqlalchemy import Date, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProjectStatus(str, Enum):
    PENDING_APPROVAL = "pending_approval"
    ACTIVE = "active"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class Project(Base):
    """
    Dual-control Project Creation & Governance model.

    A Sector Manager submits a project creation request with a proposed Project Manager
    from their own sector. Leadership confirms or rejects the creation request before
    the project transitions to 'active'.
    """

    __tablename__ = "projects_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    client_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)

    # Client sector ownership (design | marketing | technology | robotics)
    department_code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    department_name: Mapped[str] = mapped_column(String(100), nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), default=ProjectStatus.PENDING_APPROVAL.value, index=True, nullable=False
    )

    # Actors (logical FKs to identity_users — queried via identity_contract)
    created_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    project_manager_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )

    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    justification: Mapped[str] = mapped_column(String(500), nullable=False)
    review_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
