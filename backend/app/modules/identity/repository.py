from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.modules.identity.models import (
    AccountRequest,
    AccountRequestStatus,
    Department,
    OAuthExchangeCode,
    RefreshToken,
    SecurityAuditLog,
    User,
    UserPrivacySetting,
    UserRole,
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

    def get_user_by_google_sub(self, db: Session, google_sub: str) -> User | None:
        stmt = (
            select(User)
            .options(
                joinedload(User.department),
                joinedload(User.manager),
                joinedload(User.privacy_setting),
            )
            .where(User.google_sub == google_sub)
        )
        return db.execute(stmt).unique().scalar_one_or_none()

    def get_oauth_exchange_code_by_hash(
        self, db: Session, code_hash: str
    ) -> OAuthExchangeCode | None:
        return db.scalar(select(OAuthExchangeCode).where(OAuthExchangeCode.code_hash == code_hash))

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
        return record

    def list_audit_logs(
        self,
        db: Session,
        *,
        event_type: str | None = None,
        status: str | None = None,
        actor_email: str | None = None,
        limit: int = 100,
    ) -> list[SecurityAuditLog]:
        stmt = select(SecurityAuditLog).order_by(SecurityAuditLog.created_at.desc()).limit(limit)
        if event_type:
            stmt = stmt.where(SecurityAuditLog.event_type == event_type)
        if status:
            stmt = stmt.where(SecurityAuditLog.status == status)
        if actor_email:
            stmt = stmt.where(func.lower(SecurityAuditLog.actor_email).like(f"%{actor_email.strip().lower()}%"))
        return list(db.scalars(stmt).all())

    def list_user_work_audit_logs(
        self,
        db: Session,
        *,
        actor_user_id: str,
        event_types: list[str],
    ) -> list[SecurityAuditLog]:
        if not event_types:
            return []
        stmt = (
            select(SecurityAuditLog)
            .where(
                SecurityAuditLog.actor_user_id == actor_user_id,
                SecurityAuditLog.status == "success",
                SecurityAuditLog.event_type.in_(event_types),
            )
            .order_by(SecurityAuditLog.created_at.asc())
        )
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

    def delete_user_cleanly(self, db: Session, user: User, *, fallback_actor_id: str) -> None:
        """
        Permanently removes a terminated user row while preserving audit logs & request history
        so the email address can be reused immediately.
        """
        uid = user.id

        # Clear manager_id on any direct reports
        subordinates = list(db.scalars(select(User).where(User.manager_id == uid)).all())
        for sub in subordinates:
            sub.manager_id = None

        # Delete single-use OAuth exchange codes
        codes = list(
            db.scalars(select(OAuthExchangeCode).where(OAuthExchangeCode.user_id == uid)).all()
        )
        for code_row in codes:
            db.delete(code_row)

        # Detach account request FKs while keeping payload_json (name/email/reason) intact
        reqs_as_target = list(
            db.scalars(select(AccountRequest).where(AccountRequest.target_user_id == uid)).all()
        )
        for r in reqs_as_target:
            r.target_user_id = None

        reqs_as_reviewer = list(
            db.scalars(select(AccountRequest).where(AccountRequest.reviewed_by_user_id == uid)).all()
        )
        for r in reqs_as_reviewer:
            r.reviewed_by_user_id = None

        reqs_as_requester = list(
            db.scalars(select(AccountRequest).where(AccountRequest.requested_by_user_id == uid)).all()
        )
        for r in reqs_as_requester:
            r.requested_by_user_id = fallback_actor_id

        db.flush()
        db.delete(user)
        db.flush()


identity_repo = IdentityRepository()
