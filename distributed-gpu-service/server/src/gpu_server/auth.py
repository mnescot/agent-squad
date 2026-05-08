from __future__ import annotations

from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import ServerSettings

_bearer = HTTPBearer(auto_error=False)


def _decode(token: str, settings: ServerSettings) -> dict:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token") from exc


def get_settings(request: Request) -> ServerSettings:
    return request.app.state.settings


def require_user(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    return _decode(creds.credentials, get_settings(request))


def authorize_ws_token(token: str | None, settings: ServerSettings) -> dict:
    """WebSocket endpoints accept the token via ``?token=`` because browsers
    cannot set arbitrary headers when opening a WebSocket."""

    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing token")
    return _decode(token, settings)
