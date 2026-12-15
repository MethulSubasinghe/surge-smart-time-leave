import uuid
from datetime import date, datetime, timezone
from enum import Enum

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, JSONDocument


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DepartmentKind(str, Enum):
    SECTOR = "sector"
    INTERNAL = "internal"


class DepartmentCode(str, Enum):
    DESIGN = "design"
    MARKETING = "marketing"
    TECHNOLOGY = "technology"
    ROBOTICS = "robotics"
    HR = "hr"
    IT = "it"
    LEADERSHIP = "leadership"


class UserRole(str, Enum):
    LEADERSHIP = "leadership"
    MANAGER = "manager"
    EMPLOYEE = "employee"


class EmploymentType(str, Enum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    INTERN = "intern"
    CONSULTANT = "consultant"


class AccountRequestType(str, Enum):
    ONBOARDING = "onboarding"
    DEACTIVATION = "deactivation"
    REACTIVATION = "reactivation"


class AccountRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


EMPLOYMENT_CONTRACT_DEFAULTS: dict[EmploymentType, dict[str, float | bool]] = {
    EmploymentType.FULL_TIME: {"weekly_capacity_hours": 40.0, "paid_leave_eligible": True},
    EmploymentType.PART_TIME: {"weekly_capacity_hours": 20.0, "paid_leave_eligible": True},
    EmploymentType.INTERN: {"weekly_capacity_hours": 30.0, "paid_leave_eligible": True},
    EmploymentType.CONSULTANT: {"weekly_capacity_hours": 40.0, "paid_leave_eligible": False},
}


class Department(Base):
    __tablename__ = "identity_departments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # sector | internal
    has_manager: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    users: Mapped[list["User"]] = relationship("User", back_populates="department")


class User(Base):
    __tablename__ = "identity_users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # Organizational hierarchy role: leadership | manager | employee
    role: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    department_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_departments.id"), index=True, nullable=False
    )
    job_title: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    # Employment type & contracted capacity baseline
    employment_type: Mapped[str] = mapped_column(
        String(32), default=EmploymentType.FULL_TIME.value, nullable=False
    )
    weekly_capacity_hours: Mapped[float] = mapped_column(Float, default=40.0, nullable=False)
    paid_leave_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    contract_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    contract_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Reporting line: Employees answer to their Department Manager
    manager_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=True
    )

    # Account security state
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    department: Mapped[Department] = relationship("Department", back_populates="users")
    manager: Mapped["User | None"] = relationship("User", remote_side=[id], foreign_keys=[manager_id])
    privacy_setting: Mapped["UserPrivacySetting | None"] = relationship(
        "UserPrivacySetting", back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    pm_elevations: Mapped[list["PmElevation"]] = relationship(
        "PmElevation",
        back_populates="user",
        foreign_keys="PmElevation.user_id",
        cascade="all, delete-orphan",
    )
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        "RefreshToken", back_populates="user", cascade="all, delete-orphan"
    )


class PmElevation(Base):
    """
    Manager-granted, project-scoped Project Manager elevation for an employee within
    the manager's own department. The elevated employee still answers to their Department Manager.
    """

    __tablename__ = "identity_pm_elevations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    department_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_departments.id"), index=True, nullable=False
    )
    granted_by_manager_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=False
    )
    project_scope_code: Mapped[str] = mapped_column(String(40), nullable=False)
    project_scope_name: Mapped[str] = mapped_column(String(160), nullable=False)
    # Populated when linked to modules/projects in Part 4
    project_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )

    user: Mapped[User] = relationship("User", back_populates="pm_elevations", foreign_keys=[user_id])
    department: Mapped[Department] = relationship("Department")
    granted_by: Mapped[User] = relationship("User", foreign_keys=[granted_by_manager_id])


class RefreshToken(Base):
    __tablename__ = "identity_refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    token_family_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_agent: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user: Mapped[User] = relationship("User", back_populates="refresh_tokens")


class UserPrivacySetting(Base):
    """Per-user consent toggles for Part 2 Worktool integrations & visibility."""

    __tablename__ = "identity_privacy_settings"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), primary_key=True
    )
    timesheet_suggestions_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    calendar_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    github_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    jira_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    share_activity_titles_with_manager: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    user: Mapped[User] = relationship("User", back_populates="privacy_setting")


class SecurityAuditLog(Base):
    __tablename__ = "identity_security_audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    event_type: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_user_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    user_agent: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), index=True, nullable=False)  # success | failure | denied
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSONDocument, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)


class AccountRequest(Base):
    """
    Dual-control HR -> IT account lifecycle workflow.
    HR submits onboarding, deactivation, or reactivation requests as the source of truth;
    IT reviews and approves/rejects to actually create or deactivate accounts.
    """

    __tablename__ = "identity_account_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    request_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=AccountRequestStatus.PENDING.value, index=True, nullable=False
    )
    requested_by_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=False
    )
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), nullable=True
    )
    target_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("identity_users.id"), index=True, nullable=True
    )
    payload_json: Mapped[dict] = mapped_column(JSONDocument, default=dict, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    review_note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requested_by: Mapped[User] = relationship("User", foreign_keys=[requested_by_user_id])
    reviewed_by: Mapped[User | None] = relationship("User", foreign_keys=[reviewed_by_user_id])
    target_user: Mapped[User | None] = relationship("User", foreign_keys=[target_user_id])
