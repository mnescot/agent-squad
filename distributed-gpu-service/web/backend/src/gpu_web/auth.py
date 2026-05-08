from __future__ import annotations

import logging
import secrets
import time
from typing import Annotated, Any

import jwt
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from .config import WebSettings

log = logging.getLogger(__name__)


def build_oauth(settings: WebSettings) -> OAuth:
    """Configure Authlib clients for personal Microsoft and Google accounts.

    The Microsoft tenant is hard-coded to ``consumers``, which restricts the
    OAuth flow to personal Microsoft accounts (Outlook, Live, Hotmail) only -
    work/school accounts cannot sign in.
    """

    oauth = OAuth()
    if settings.google_client_id and settings.google_client_secret:
        oauth.register(
            name="google",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            server_metadata_url=(
                "https://accounts.google.com/.well-known/openid-configuration"
            ),
            client_kwargs={"scope": "openid email profile"},
        )
    if settings.microsoft_client_id and settings.microsoft_client_secret:
        oauth.register(
            name="microsoft",
            client_id=settings.microsoft_client_id,
            client_secret=settings.microsoft_client_secret,
            server_metadata_url=(
                "https://login.microsoftonline.com/consumers/v2.0/"
                ".well-known/openid-configuration"
            ),
            client_kwargs={"scope": "openid email profile offline_access"},
        )
    return oauth


def issue_session(settings: WebSettings, *, sub: str, email: str, provider: str) -> str:
    """Issue the session JWT used both for browser cookies and as the bearer
    token forwarded to the GPU server. Both sides validate using the same
    shared secret (``GPU_SERVER_JWT_SECRET``)."""

    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": settings.gpu_server_jwt_issuer,
        "aud": settings.gpu_server_jwt_audience,
        "sub": sub,
        "email": email,
        "provider": provider,
        "iat": now,
        "exp": now + settings.jwt_session_seconds,
        "jti": secrets.token_urlsafe(16),
    }
    return jwt.encode(payload, settings.gpu_server_jwt_secret, algorithm="HS256")


def decode_session(settings: WebSettings, token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        settings.gpu_server_jwt_secret,
        algorithms=["HS256"],
        audience=settings.gpu_server_jwt_audience,
        issuer=settings.gpu_server_jwt_issuer,
    )


def current_user(request: Request) -> dict[str, Any]:
    """Reads the session cookie set after a successful OAuth login."""

    settings: WebSettings = request.app.state.settings
    token = request.cookies.get("gpu_session")
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in")
    try:
        return decode_session(settings, token)
    except jwt.PyJWTError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid session") from e


CurrentUser = Annotated[dict, Depends(current_user)]


def _is_allowed(settings: WebSettings, provider: str, email: str) -> bool:
    email = email.lower()
    if provider == "google":
        return email in settings.allowed_google_emails
    if provider == "microsoft":
        return email in settings.allowed_microsoft_emails
    return False


def make_router() -> APIRouter:
    router = APIRouter()

    @router.get("/auth/login/{provider}")
    async def login(provider: str, request: Request) -> RedirectResponse:
        oauth: OAuth = request.app.state.oauth
        client = oauth.create_client(provider)
        if client is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown provider {provider!r}")
        redirect_uri = str(request.url_for("auth_callback", provider=provider))
        return await client.authorize_redirect(request, redirect_uri)

    @router.get("/auth/callback/{provider}", name="auth_callback")
    async def callback(provider: str, request: Request):
        settings: WebSettings = request.app.state.settings
        oauth: OAuth = request.app.state.oauth
        client = oauth.create_client(provider)
        if client is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown provider {provider!r}")
        try:
            token = await client.authorize_access_token(request)
        except OAuthError as e:
            log.warning("OAuth error for %s: %s", provider, e)
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "OAuth failure") from e

        userinfo = token.get("userinfo")
        if not userinfo:
            userinfo = await client.userinfo(token=token)
        email = (userinfo.get("email") or "").lower()
        sub = userinfo.get("sub") or userinfo.get("oid") or email
        if not email or not sub:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "missing email")
        if not _is_allowed(settings, provider, email):
            log.warning("denied %s sign-in for %s (not on allowlist)", provider, email)
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"{email} is not on the allowlist for this service",
            )

        session_jwt = issue_session(settings, sub=sub, email=email, provider=provider)
        response = RedirectResponse(url="/")
        response.set_cookie(
            "gpu_session",
            session_jwt,
            max_age=settings.jwt_session_seconds,
            httponly=True,
            secure=settings.public_base_url.startswith("https://"),
            samesite="lax",
            path="/",
        )
        return response

    @router.post("/auth/logout")
    async def logout() -> dict:
        response = RedirectResponse(url="/", status_code=303)
        response.delete_cookie("gpu_session", path="/")
        return response  # type: ignore[return-value]

    @router.get("/auth/me")
    async def me(user: CurrentUser) -> dict:
        return {
            "email": user["email"],
            "provider": user["provider"],
            "exp": user["exp"],
        }

    @router.get("/auth/api-token")
    async def api_token(user: CurrentUser, request: Request) -> dict:
        """Returns the JWT the browser holds, so a logged-in user can paste it
        into ``~/.gpuc/config.toml`` for use with the CLI."""

        token = request.cookies.get("gpu_session")
        return {"token": token, "expires_at": user["exp"]}

    return router
