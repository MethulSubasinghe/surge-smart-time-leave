import uuid
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProjectStatus(str, Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class ResourceAccessLevel(str, Enum):
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


class ResourceAccessStatus(str, Enum):
    PENDING = "pending"
    GRANTED = "granted"
    REJECTED = "rejected"
    REVOKED = "revoked"
    CANCELLED = "cancelled"


class Project(Base):
    """
    Jira-Synced Project Registry.

    Projects are NEVER created manually inside Surge — their key, name, description,
    type, and Jira lead are drawn strictly from Surge's connected Jira Cloud site.
    Surge tracks internal governance only: Sector ownership, assigned Sector PM,
    optional linked GitHub repository, assigned employees, and IT resource access.
    """

    __tablename__ = "projects_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    # Canonical Jira Project Key (e.g. ATL, SURGE) — read-only from Jira
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    jira_project_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    jira_project_type: Mapped[str] = mapped_column(String(64), default="software", nullable=False)
    jira_lead_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    jira_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    atlassian_team_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)

    # Optional Surge GitHub repository mapping (e.g. surge-org/atlas-api)
    github_repo: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    # Client sector ownership (design | marketing | technology | robotics)
    department_code: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    department_name: Mapped[str] = mapped_column(String(100), nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), default=ProjectStatus.ACTIVE.value, index=True, nullable=False
    )

    # Actors (logical FKs to identity_users — queried via identity_contract)
    created_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    project_manager_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )

    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class ProjectMember(Base):
    """
    Sector Manager assignment of an active sector employee to an active project.
    """

    __tablename__ = "projects_members"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    role_on_project: Mapped[str] = mapped_column(String(120), default="Contributor", nullable=False)
    assigned_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )


class ProjectResourceAccessRequest(Base):
    """
    PM -> IT project resource access workflow (connected to company Jira, GitHub, or Calendar).
    A Project Manager requests resource access for an employee assigned to their project;
    IT reviews and grants/rejects/revokes access.
    """

    __tablename__ = "projects_resource_access_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=False
    )
    target_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    requested_by_pm_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    reviewed_by_it_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )

    provider: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # jira | github | google_calendar
    resource_identifier: Mapped[str] = mapped_column(String(200), nullable=False)
    access_level: Mapped[str] = mapped_column(
        String(20), default=ResourceAccessLevel.WRITE.value, nullable=False
    )
    external_username: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    justification: Mapped[str] = mapped_column(String(500), nullable=False)

    status: Mapped[str] = mapped_column(
        String(24), default=ResourceAccessStatus.PENDING.value, index=True, nullable=False
    )
    worktool_sync_status: Mapped[str] = mapped_column(String(32), default="not_synced", nullable=False)
    worktool_sync_detail: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    review_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True, nullable=False
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
