import uuid
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.events import DomainEvent, event_bus
from app.modules.identity.models import (
    AccountRequest,
    AccountRequestStatus,
    AccountRequestType,
    Department,
    RefreshToken,
    SecurityAuditLog,
    User,
    UserPrivacySetting,
    UserRole,
)


# Metadata keys that name a record; the audit viewer's record filter searches these.
AUDIT_RECORD_KEYS = (
    "project_id", "timesheet_id", "approval_id", "line_id", "access_request_id", "resource_id",
    "membership_id", "external_identity_id", "request_id", "activity_id",
)


class IdentityRepository:
    """Data-access layer strictly scoped to identity-owned tables."""

    def list_departments(self, db: Session) -> list[Department]:
        stmt = select(Department).order_by(Department.kind.desc(), Department.name.asc())
        return list(db.scalars(stmt).all())

    def get_department_by_code(self, db: Session, code: str) -> Department | None:
        return db.scalar(select(Department).where(Department.code == code))

    def get_department_by_id(self, db: Session, department_id: str) -> Department | None:
        return db.scalar(select(Department).where(Department.id == department_id))

    def get_department_manager(self, db: Session, department_id: str) -> User | None:
        stmt = (
            select(User)
            .options(joinedload(User.department))
            .where(
                User.department_id == department_id,
                User.role == UserRole.MANAGER.value,
                User.is_active.is_(True),
            )
        )
        return db.scalar(stmt)

    def get_user_by_id(self, db: Session, user_id: str) -> User | None:
        stmt = (
            select(User)
            .options(
                joinedload(User.department),
                joinedload(User.manager),
                joinedload(User.privacy_setting),
            )
            .where(User.id == user_id)
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def get_user_by_email(self, db: Session, email: str) -> User | None:
        normalized = email.strip().lower()
        stmt = (
            select(User)
            .options(
                joinedload(User.department),
                joinedload(User.manager),
                joinedload(User.privacy_setting),
            )
            .where(func.lower(User.email) == normalized)
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def list_users(
        self,
        db: Session,
        *,
        department_code: str | None = None,
        role: str | None = None,
        employment_type: str | None = None,
        is_active: bool | None = None,
        search: str | None = None,
    ) -> list[User]:
        stmt = (
            select(User)
            .join(Department, User.department_id == Department.id)
            .options(
                joinedload(User.department),
                joinedload(User.manager),
                joinedload(User.privacy_setting),
            )
            .order_by(Department.kind.desc(), Department.name.asc(), User.role.desc(), User.full_name.asc())
        )
        if department_code:
            stmt = stmt.where(Department.code == department_code)
        if role:
            stmt = stmt.where(User.role == role)
        if employment_type:
            stmt = stmt.where(User.employment_type == employment_type)
        if is_active is not None:
            stmt = stmt.where(User.is_active.is_(is_active))
        if search:
            like = f"%{search.strip().lower()}%"
            stmt = stmt.where(
                func.lower(User.full_name).like(like)
                | func.lower(User.email).like(like)
                | func.lower(User.job_title).like(like)
            )
        return list(db.execute(stmt).unique().scalars().all())

    def last_deactivations(self, db: Session) -> dict[str, datetime]:
        """When IT last deactivated each person, also if the account is active again."""
        rows = db.execute(
            select(AccountRequest.target_user_id, func.max(AccountRequest.reviewed_at))
            .where(
                AccountRequest.request_type == AccountRequestType.DEACTIVATION.value,
                AccountRequest.status == AccountRequestStatus.APPROVED.value,
            )
            .group_by(AccountRequest.target_user_id)
        )
        return {user_id: reviewed_at for user_id, reviewed_at in rows}

    def get_or_create_privacy(self, db: Session, user_id: str) -> UserPrivacySetting:
        setting = db.scalar(select(UserPrivacySetting).where(UserPrivacySetting.user_id == user_id))
        if setting is None:
            setting = UserPrivacySetting(user_id=user_id)
            db.add(setting)
            db.flush()
        return setting

    def get_refresh_token_by_hash(self, db: Session, token_hash: str) -> RefreshToken | None:
        return db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))

    def list_active_sessions(self, db: Session, user_id: str) -> list[RefreshToken]:
        now = datetime.now(timezone.utc)
        stmt = (
            select(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .order_by(RefreshToken.created_at.desc())
        )
        return list(db.scalars(stmt).all())

    def get_session_by_id(self, db: Session, session_id: str, user_id: str) -> RefreshToken | None:
        return db.scalar(
            select(RefreshToken).where(
                RefreshToken.id == session_id,
                RefreshToken.user_id == user_id,
            )
        )

    def session_is_active(self, db: Session, token_family_id: str, user_id: str) -> bool:
        return db.scalar(
            select(RefreshToken.id).where(
                RefreshToken.token_family_id == token_family_id,
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > datetime.now(timezone.utc),
            ).limit(1)
        ) is not None

    def revoke_all_user_tokens(self, db: Session, user_id: str) -> int:
        now = datetime.now(timezone.utc)
        tokens = list(
            db.scalars(
                select(RefreshToken).where(
                    RefreshToken.user_id == user_id,
                    RefreshToken.revoked_at.is_(None),
                )
            ).all()
        )
        for token in tokens:
            token.revoked_at = now
        return len(tokens)

    def revoke_token_family(self, db: Session, token_family_id: str) -> int:
        now = datetime.now(timezone.utc)
        tokens = list(
            db.scalars(
                select(RefreshToken).where(
                    RefreshToken.token_family_id == token_family_id,
                    RefreshToken.revoked_at.is_(None),
                )
            ).all()
        )
        for token in tokens:
            token.revoked_at = now
        return len(tokens)

    def add_audit_log(
        self,
        db: Session,
        *,
        event_type: str,
        status: str,
        detail: str = "",
        actor_user_id: str | None = None,
        actor_email: str | None = None,
        target_user_id: str | None = None,
        ip_address: str = "",
        user_agent: str = "",
        metadata_json: dict | None = None,
    ) -> SecurityAuditLog:
        record = SecurityAuditLog(
            id=str(uuid.uuid4()),  # set now, not at flush: the event below names this row
            created_at=datetime.now(timezone.utc),
            event_type=event_type,
            actor_user_id=actor_user_id,
            actor_email=actor_email,
            target_user_id=target_user_id,
            ip_address=ip_address[:64],
            user_agent=user_agent[:255],
            status=status,
            detail=detail,
            metadata_json=metadata_json or {},
        )
        db.add(record)
        # Fires inside the caller's open transaction (unlike other events), so what subscribers write commits or
        # rolls back with this row; a subscriber must therefore never raise (the bus would roll the caller back).
        event_bus.publish(DomainEvent("identity.audit_recorded", payload={
            "audit_id": record.id, "event_type": event_type, "status": status, "actor_user_id": actor_user_id,
            "target_user_id": target_user_id, "metadata": dict(record.metadata_json), "occurred_at": record.created_at,
        }, db=db))
        return record

    def list_audit_logs(
        self,
        db: Session,
        *,
        event_type: str | None = None,
        status: str | None = None,
        actor_email: str | None = None,
        target_user_id: str | None = None,
        record_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 100,
    ) -> list[SecurityAuditLog]:
        """since inclusive, until exclusive; record_id matches the target or any record id in the metadata."""
        stmt = select(SecurityAuditLog).order_by(SecurityAuditLog.created_at.desc()).limit(limit)
        if event_type:
            stmt = stmt.where(SecurityAuditLog.event_type == event_type)
        if status:
            stmt = stmt.where(SecurityAuditLog.status == status)
        if actor_email:
            stmt = stmt.where(func.lower(SecurityAuditLog.actor_email).like(f"%{actor_email.strip().lower()}%"))
        if target_user_id:
            stmt = stmt.where(SecurityAuditLog.target_user_id == target_user_id)
        if record_id:
            meta = SecurityAuditLog.metadata_json
            stmt = stmt.where(or_(
                SecurityAuditLog.target_user_id == record_id,
                *(meta[key].as_string() == record_id for key in AUDIT_RECORD_KEYS),
            ))
        if since:
            stmt = stmt.where(SecurityAuditLog.created_at >= since)
        if until:
            stmt = stmt.where(SecurityAuditLog.created_at < until)
        return list(db.scalars(stmt).all())

    def list_account_requests(
        self,
        db: Session,
        *,
        status_filter: str | None = None,
        request_type: str | None = None,
    ) -> list[AccountRequest]:
        stmt = (
            select(AccountRequest)
            .options(
                joinedload(AccountRequest.requested_by),
                joinedload(AccountRequest.reviewed_by),
                joinedload(AccountRequest.target_user),
            )
            .order_by(AccountRequest.created_at.desc())
        )
        if status_filter:
            stmt = stmt.where(AccountRequest.status == status_filter)
        if request_type:
            stmt = stmt.where(AccountRequest.request_type == request_type)
        return list(db.execute(stmt).unique().scalars().all())

    def get_account_request(self, db: Session, request_id: str) -> AccountRequest | None:
        stmt = (
            select(AccountRequest)
            .options(
                joinedload(AccountRequest.requested_by),
                joinedload(AccountRequest.reviewed_by),
                joinedload(AccountRequest.target_user),
            )
            .where(AccountRequest.id == request_id)
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def find_pending_onboarding_by_email(self, db: Session, email: str) -> AccountRequest | None:
        normalized = email.strip().lower()
        pending = self.list_account_requests(
            db, status_filter=AccountRequestStatus.PENDING.value, request_type="onboarding"
        )
        for req in pending:
            if str(req.payload_json.get("email", "")).strip().lower() == normalized:
                return req
        return None

    def find_pending_lifecycle_for_user(
        self, db: Session, target_user_id: str, request_type: str
    ) -> AccountRequest | None:
        stmt = select(AccountRequest).where(
            AccountRequest.target_user_id == target_user_id,
            AccountRequest.request_type == request_type,
            AccountRequest.status == AccountRequestStatus.PENDING.value,
        )
        return db.scalar(stmt)


identity_repo = IdentityRepository()
