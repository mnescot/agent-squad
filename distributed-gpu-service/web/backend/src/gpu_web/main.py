from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .auth import build_oauth, current_user, make_router as auth_router
from .config import WebSettings
from .proxy import make_router as proxy_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: WebSettings = app.state.settings
    verify: bool | str = settings.gpu_server_verify_tls
    if settings.gpu_server_ca_bundle:
        verify = settings.gpu_server_ca_bundle
    app.state.gpu_http = httpx.AsyncClient(
        timeout=httpx.Timeout(30.0, read=600.0), verify=verify
    )
    app.state.oauth = build_oauth(settings)
    try:
        yield
    finally:
        await app.state.gpu_http.aclose()


def create_app(settings: WebSettings | None = None) -> FastAPI:
    settings = settings or WebSettings()  # type: ignore[call-arg]
    app = FastAPI(title="GPU Web", version=__version__, lifespan=lifespan)
    app.state.settings = settings

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        same_site="lax",
        https_only=settings.public_base_url.startswith("https://"),
    )

    app.include_router(auth_router())
    app.include_router(proxy_router())

    static_dir = settings.static_dir
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def root(request: Request) -> HTMLResponse:
        try:
            current_user(request)
        except Exception:
            return RedirectResponse(url="/signin")  # type: ignore[return-value]
        index = static_dir / "index.html"
        if not index.is_file():
            return HTMLResponse(
                "<h1>GPU Web</h1><p>frontend missing</p>", status_code=200
            )
        return HTMLResponse(index.read_text(encoding="utf-8"))

    @app.get("/signin", response_class=HTMLResponse)
    async def signin() -> HTMLResponse:
        page = static_dir / "signin.html"
        if page.is_file():
            return HTMLResponse(page.read_text(encoding="utf-8"))
        return HTMLResponse(
            """<!doctype html><meta charset=utf-8><title>Sign in</title>
            <h1>Sign in</h1>
            <p><a href=/auth/login/google>Sign in with Google</a></p>
            <p><a href=/auth/login/microsoft>Sign in with Microsoft</a></p>
            """
        )

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "version": __version__}

    return app


def run() -> None:
    import uvicorn

    settings = WebSettings()  # type: ignore[call-arg]
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    run()
