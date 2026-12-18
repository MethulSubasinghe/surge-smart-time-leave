from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import decode_access_token
from app.modules.identity.models import User
from app.modules.identity.repository import identity_repo
from app.modules.identity.schemas import (
    AccountRequestOut,
    AccountRequestReview,
    AuditLogOut,
    ChangePasswordRequest,
    DemoAccountOut,
    DemoLoginRequest,
    DepartmentHierarchyOut,
    DepartmentSummaryOut,
    GoogleAuthConfigOut,
    GoogleExchangeRequest,
    LifecycleRequestCreate,
    LoginRequest,
    LogoutRequest,
    OnboardingRequestCreate,
    PrivacySettingsOut,
    PrivacySettingsUpdate,
    ProvisionWorktoolsRequest,
    RefreshRequest,
    ResetPasswordRequest,
    SessionOut,
    TokenResponse,
    UserCreateRequest,
    UserOut,
    UserStatusRequest,
    UserUpdateRequest,
)
from app.modules.identity.service import RequestContext, identity_service

REFRESH_COOKIE_NAME = "surge_refresh_token"
bearer_scheme = HTTPBearer(auto_error=False)

router = APIRouter(tags=["Identity, Hierarchy & Security"])


def get_request_context(request: Request) -> RequestContext:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    client_ip = forwarded or (request.client.host if request.client else "")
    user_agent = request.headers.get("user-agent", "")
    return RequestContext(ip_address=client_ip, user_agent=user_agent)


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        path="/api/auth",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/auth")


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token.",
        )
    try:
        payload = decode_access_token(credentials.credentials)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token expired.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token.",
        ) from exc

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject.")

    user = identity_repo.get_user_by_id(db, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive or no longer exists.",
        )
    return user


def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User | None:
    if credentials is None:
        return None
    try:
        return get_current_user(credentials, db)
    except HTTPException:
        return None


# ---------- Authentication Endpoints (Pure Google SSO) ----------


@router.get("/api/auth/google/config", response_model=GoogleAuthConfigOut)
def get_google_auth_config():
    return identity_service.get_google_auth_config()


@router.get("/api/auth/google/login")
def start_google_login():
    auth_url = identity_service.start_google_login()
    return RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)


@router.get("/api/auth/google/callback")
def google_oauth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    frontend_base = get_settings().frontend_url.rstrip("/")
    try:
        exchange_code = identity_service.handle_google_callback(
            db, code=code, state=state, oauth_error=error, ctx=ctx
        )
    except HTTPException as exc:
        err_query = urlencode({"auth_error": str(exc.detail)})
        return RedirectResponse(
            url=f"{frontend_base}/?{err_query}",
            status_code=status.HTTP_302_FOUND,
        )
    ok_query = urlencode({"google_code": exchange_code})
    return RedirectResponse(
        url=f"{frontend_base}/?{ok_query}",
        status_code=status.HTTP_302_FOUND,
    )


@router.post("/api/auth/google/exchange", response_model=TokenResponse)
def exchange_google_code(
    payload: GoogleExchangeRequest,
    response: Response,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    token_response = identity_service.exchange_google_code(db, payload.code, ctx)
    _set_refresh_cookie(response, token_response.refresh_token)
    return token_response


@router.get("/api/auth/demo-accounts", response_model=list[DemoAccountOut])
def list_demo_accounts(db: Session = Depends(get_db)):
    return identity_service.list_demo_accounts(db)


@router.post("/api/auth/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    token_response = identity_service.login(db, payload.email, payload.password, ctx)
    _set_refresh_cookie(response, token_response.refresh_token)
    return token_response


@router.post("/api/auth/demo-login", response_model=TokenResponse)
def demo_login(
    payload: DemoLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    token_response = identity_service.demo_login(db, payload.email, ctx)
    _set_refresh_cookie(response, token_response.refresh_token)
    return token_response


@router.post("/api/auth/refresh", response_model=TokenResponse)
def refresh_tokens(
    response: Response,
    payload: RefreshRequest | None = None,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    raw_token = (payload.refresh_token if payload and payload.refresh_token else None) or refresh_cookie
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token required.")
    token_response = identity_service.refresh_session(db, raw_token, ctx)
    _set_refresh_cookie(response, token_response.refresh_token)
    return token_response


@router.post("/api/auth/logout")
def logout(
    response: Response,
    payload: LogoutRequest | None = None,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    actor: User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    raw_token = (payload.refresh_token if payload and payload.refresh_token else None) or refresh_cookie
    identity_service.logout(db, raw_token, actor, ctx)
    _clear_refresh_cookie(response)
    return {"message": "Logged out successfully."}


@router.post("/api/auth/logout-all")
def logout_all(
    response: Response,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    count = identity_service.logout_all(db, actor, ctx)
    _clear_refresh_cookie(response)
    return {"message": f"Signed out of all devices ({count} session(s) revoked).", "revoked_sessions": count}


@router.get("/api/auth/me", response_model=UserOut)
def get_me(actor: User = Depends(get_current_user), db: Session = Depends(get_db)):
    identity_repo.get_or_create_privacy(db, actor.id)
    db.commit()
    refreshed = identity_repo.get_user_by_id(db, actor.id)
    assert refreshed is not None
    return identity_service.serialize_user(refreshed, include_privacy=True)


@router.put("/api/auth/me/password")
def change_my_password(
    payload: ChangePasswordRequest,
    response: Response,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    identity_service.change_my_password(db, actor, payload.current_password, payload.new_password, ctx)
    _clear_refresh_cookie(response)
    return {"message": "Password updated. All active sessions have been revoked; please sign in again."}


@router.get("/api/auth/me/sessions", response_model=list[SessionOut])
def list_my_sessions(
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE_NAME),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return identity_service.list_my_sessions(db, actor, current_refresh_token=refresh_cookie)


@router.delete("/api/auth/me/sessions/{session_id}")
def revoke_my_session(
    session_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    identity_service.revoke_my_session(db, actor, session_id, ctx)
    return {"message": "Session revoked."}


@router.put("/api/auth/me/privacy", response_model=PrivacySettingsOut)
def update_my_privacy(
    payload: PrivacySettingsUpdate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.update_my_privacy(db, actor, payload, ctx)


# ---------- Departments & Hierarchy Endpoints ----------


@router.get("/api/departments", response_model=list[DepartmentSummaryOut])
def list_departments(
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return identity_service.list_departments(db, actor)


@router.get("/api/departments/{department_code}/hierarchy", response_model=DepartmentHierarchyOut)
def get_department_hierarchy(
    department_code: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.get_department_hierarchy(db, actor, department_code, ctx)


# ---------- User Management Portal Endpoints ----------


@router.get("/api/users", response_model=list[UserOut])
def list_users(
    department_code: str | None = Query(default=None),
    role: str | None = Query(default=None),
    employment_type: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.list_users(
        db,
        actor,
        ctx,
        department_code=department_code,
        role=role,
        employment_type=employment_type,
        is_active=is_active,
        search=search,
    )


@router.post("/api/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.create_user(db, actor, payload, ctx)


@router.patch("/api/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    payload: UserUpdateRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.update_user(db, actor, user_id, payload, ctx)


@router.patch("/api/users/{user_id}/status", response_model=UserOut)
def update_user_status(
    user_id: str,
    payload: UserStatusRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.update_user_status(db, actor, user_id, payload, ctx)


@router.post("/api/users/{user_id}/reset-password")
def reset_user_password(
    user_id: str,
    payload: ResetPasswordRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.reset_user_password(db, actor, user_id, payload.new_password, payload.reason, ctx)


@router.post("/api/users/{user_id}/provision-worktools")
def provision_user_org_worktools(
    user_id: str,
    payload: ProvisionWorktoolsRequest,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.provision_user_org_worktools(db, actor, user_id, payload, ctx)


@router.post("/api/users/{user_id}/revoke-sessions")
def revoke_user_sessions(
    user_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.revoke_user_sessions_by_it(db, actor, user_id, ctx)


# ---------- HR -> IT Dual-Control Account Request Endpoints ----------


@router.get("/api/account-requests", response_model=list[AccountRequestOut])
def list_account_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    request_type: str | None = Query(default=None),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.list_account_requests(
        db, actor, ctx, status_filter=status_filter, request_type=request_type
    )


@router.post(
    "/api/account-requests/onboarding",
    response_model=AccountRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def submit_onboarding_request(
    payload: OnboardingRequestCreate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.submit_onboarding_request(db, actor, payload, ctx)


@router.post(
    "/api/account-requests/lifecycle",
    response_model=AccountRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def submit_lifecycle_request(
    payload: LifecycleRequestCreate,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.submit_lifecycle_request(db, actor, payload, ctx)


@router.delete("/api/account-requests/{request_id}", response_model=AccountRequestOut)
def cancel_account_request(
    request_id: str,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.cancel_account_request(db, actor, request_id, ctx)


@router.post("/api/account-requests/{request_id}/review", response_model=AccountRequestOut)
def review_account_request(
    request_id: str,
    payload: AccountRequestReview,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.review_account_request(db, actor, request_id, payload, ctx)


# ---------- Security Audit Log Endpoints ----------


@router.get("/api/security/audit-logs", response_model=list[AuditLogOut])
def list_audit_logs(
    event_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    actor_email: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    return identity_service.list_audit_logs(
        db,
        actor,
        ctx,
        event_type=event_type,
        status_filter=status_filter,
        actor_email=actor_email,
        limit=limit,
    )
