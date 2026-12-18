from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, status

from app.core.config import get_settings

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


@dataclass(frozen=True)
class GoogleUserInfo:
    sub: str
    email: str
    email_verified: bool
    full_name: str
    avatar_url: str
    hosted_domain: str | None = None


class GoogleOAuthClient:
    """Handles Google OAuth 2.0 / OpenID Connect authorization & profile verification."""

    def is_configured(self) -> bool:
        settings = get_settings()
        return bool(
            settings.google_oauth_client_id.strip()
            and settings.google_oauth_client_secret.strip()
        )

    def build_authorization_url(self, state: str) -> str:
        settings = get_settings()
        if not self.is_configured():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Google SSO is not configured yet. Set GOOGLE_OAUTH_CLIENT_ID and "
                    "GOOGLE_OAUTH_CLIENT_SECRET in backend/.env."
                ),
            )
        params: dict[str, str] = {
            "client_id": settings.google_oauth_client_id.strip(),
            "redirect_uri": settings.google_oauth_redirect_uri.strip(),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
            "access_type": "online",
        }
        allowed = settings.google_allowed_domain_list
        if len(allowed) == 1:
            params["hd"] = allowed[0]
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def exchange_code_for_userinfo(self, code: str) -> GoogleUserInfo:
        settings = get_settings()
        if not self.is_configured():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Google SSO is not configured on the server.",
            )

        try:
            with httpx.Client(timeout=15.0) as client:
                token_resp = client.post(
                    GOOGLE_TOKEN_URL,
                    data={
                        "code": code,
                        "client_id": settings.google_oauth_client_id.strip(),
                        "client_secret": settings.google_oauth_client_secret.strip(),
                        "redirect_uri": settings.google_oauth_redirect_uri.strip(),
                        "grant_type": "authorization_code",
                    },
                )
                if token_resp.status_code != 200:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Google authorization code exchange failed. Please try signing in again.",
                    )
                token_data = token_resp.json()
                google_access_token = token_data.get("access_token")
                if not google_access_token:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Google did not return a valid access token.",
                    )

                userinfo_resp = client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {google_access_token}"},
                )
                if userinfo_resp.status_code != 200:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Unable to retrieve verified Google account profile.",
                    )
                profile = userinfo_resp.json()
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not reach Google authentication servers. Please try again.",
            ) from exc

        sub = str(profile.get("sub") or "").strip()
        email = str(profile.get("email") or "").strip().lower()
        email_verified = bool(profile.get("email_verified"))
        full_name = str(profile.get("name") or "").strip()
        avatar_url = str(profile.get("picture") or "").strip()
        hosted_domain = str(profile.get("hd") or "").strip().lower() or None

        if not sub or not email:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Google profile did not include a valid account identifier and email.",
            )

        return GoogleUserInfo(
            sub=sub,
            email=email,
            email_verified=email_verified,
            full_name=full_name,
            avatar_url=avatar_url,
            hosted_domain=hosted_domain,
        )


google_oauth_client = GoogleOAuthClient()
