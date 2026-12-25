import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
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
    CLOSED = "closed"  # was active; memberships ended on the closing day (US21)


class MembershipStatus(str, Enum):
    ACTIVE = "active"
    ENDED = "ended"


class ResourceKind(str, Enum):
    JIRA_PROJECT = "jira_project"
    GITHUB_REPO = "github_repo"
    SLACK_CHANNEL = "slack_channel"
    WORKSPACE = "workspace"
    TEST_ENVIRONMENT = "test_environment"
    DESIGN_FILE = "design_file"


class ResourceStatus(str, Enum):
    ACTIVE = "active"
    RETIRED = "retired"


class AccessRequestType(str, Enum):
    GRANT = "grant"
    REVOKE = "revoke"


class RevokeReason(str, Enum):
    """Why an access ends. Stored in AccessRequest.reason of a revoke, which the app raises itself (US31)."""

    MEMBER_REMOVED = "member_removed"
    PROJECT_CLOSED = "project_closed"
    CONTRACT_ENDED = "contract_ended"
    ACCESS_EXPIRED = "access_expired"
    ACCOUNT_DEACTIVATED = "account_deactivated"


class AccessRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class ExternalProvider(str, Enum):
    GITHUB = "github"
    JIRA = "jira"


class ExternalIdentityStatus(str, Enum):
    LINKED = "linked"
    REVOKED = "revoked"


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


class ProjectMembership(Base):
    """
    Dated assignment of a sector employee to a project (US21).

    end_date is the last day of membership (inclusive). Rows are never deleted;
    removal sets end_date and status='ended'.
    """

    __tablename__ = "projects_memberships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default=MembershipStatus.ACTIVE.value, index=True, nullable=False
    )
    created_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class ProjectAllocation(Base):
    """Planned hours of one member on one project for one Saturday-Friday week (US33). No row = "not set"."""

    __tablename__ = "projects_allocations"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", "week_start", name="uq_allocation_project_user_week"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    week_start: Mapped[date] = mapped_column(Date, index=True, nullable=False)  # a Saturday
    hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    set_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class ProjectResource(Base):
    """
    Work resource (Jira project, GitHub repo, ...) registered to a project by its PM (US29).

    ref is stored normalised (see repository.normalize_ref).
    """

    __tablename__ = "projects_resources"
    __table_args__ = (UniqueConstraint("project_id", "kind", "ref", name="uq_project_resource"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    ref: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default=ResourceStatus.ACTIVE.value, index=True, nullable=False
    )
    created_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )


class AccessRequest(Base):
    """
    PM request for IT to grant a member's access to one project resource (US30), or a revoke raised by the app
    when that access is no longer needed (US31).

    expires_at is the last day of access, defaulting to the member's contract end date. A revoke has a
    RevokeReason in reason, and the project's PM in requested_by_user_id because the column needs a person.
    """

    __tablename__ = "projects_access_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    type: Mapped[str] = mapped_column(String(16), default=AccessRequestType.GRANT.value, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default=AccessRequestStatus.PENDING.value, index=True, nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_projects.id"), index=True, nullable=False
    )
    resource_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects_resources.id"), index=True, nullable=False
    )
    target_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    requested_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    reason: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    review_note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True, nullable=False
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExternalIdentity(Base):
    """
    A person's tool account (GitHub login, Jira account ID), one per person per tool (US30).

    Recorded by IT on the first approved GitHub or Jira access request; handle is
    stored normalised (see repository.normalize_handle).
    """

    __tablename__ = "projects_external_identities"
    __table_args__ = (UniqueConstraint("provider", "handle", name="uq_external_identity_handle"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    handle: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default=ExternalIdentityStatus.LINKED.value, index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, nullable=False
    )
