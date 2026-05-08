from __future__ import annotations

import asyncio
import logging
from typing import Annotated

import httpx
import websockets
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, status
from fastapi.responses import StreamingResponse

from .auth import CurrentUser, current_user
from .config import WebSettings

log = logging.getLogger(__name__)

# Headers that must not be forwarded between hop-by-hop endpoints (RFC 7230).
_HOP = {
    "connection",
    "keep-alive",
    "transfer-encoding",
    "te",
    "trailer",
    "upgrade",
    "proxy-authorization",
    "proxy-authenticate",
    "host",
    "content-length",
}


def make_router() -> APIRouter:
    router = APIRouter()

    @router.api_route(
        "/api/v1/{path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    )
    async def proxy(
        path: str,
        request: Request,
        user: CurrentUser,
    ) -> StreamingResponse:
        settings: WebSettings = request.app.state.settings
        client: httpx.AsyncClient = request.app.state.gpu_http
        token = request.cookies.get("gpu_session", "")

        url = f"{settings.gpu_server_url.rstrip('/')}/v1/{path}"
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in _HOP and k.lower() != "cookie"
        }
        headers["Authorization"] = f"Bearer {token}"

        body = await request.body()
        try:
            upstream = await client.request(
                request.method,
                url,
                headers=headers,
                content=body,
                params=request.query_params,
            )
        except httpx.RequestError as e:
            log.warning("upstream error: %s", e)
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"GPU server unreachable: {e}"
            ) from e

        out_headers = {
            k: v for k, v in upstream.headers.items() if k.lower() not in _HOP
        }

        async def body_iter():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(
            body_iter(),
            status_code=upstream.status_code,
            headers=out_headers,
            media_type=upstream.headers.get("content-type"),
        )

    @router.websocket("/api/v1/jobs/{job_id}/logs")
    async def proxy_logs(
        websocket: WebSocket,
        job_id: str,
    ) -> None:
        settings: WebSettings = websocket.app.state.settings
        token = websocket.cookies.get("gpu_session")
        if not token:
            await websocket.close(code=4401, reason="not signed in")
            return
        try:
            current_user(websocket)  # type: ignore[arg-type]
        except HTTPException:
            await websocket.close(code=4401, reason="not signed in")
            return

        upstream_url = (
            settings.gpu_server_url.replace("https://", "wss://").replace(
                "http://", "ws://"
            )
            + f"/v1/jobs/{job_id}/logs?token={token}"
        )

        ssl_ctx = None
        if upstream_url.startswith("wss://"):
            import ssl

            ssl_ctx = ssl.create_default_context()
            if settings.gpu_server_ca_bundle:
                ssl_ctx.load_verify_locations(settings.gpu_server_ca_bundle)
            if not settings.gpu_server_verify_tls:
                ssl_ctx.check_hostname = False
                ssl_ctx.verify_mode = ssl.CERT_NONE

        await websocket.accept()
        try:
            async with websockets.connect(upstream_url, ssl=ssl_ctx) as upstream:

                async def fwd_up_to_down() -> None:
                    async for raw in upstream:
                        if isinstance(raw, bytes):
                            await websocket.send_bytes(raw)
                        else:
                            await websocket.send_text(raw)

                async def fwd_down_to_up() -> None:
                    while True:
                        msg = await websocket.receive_text()
                        await upstream.send(msg)

                done, pending = await asyncio.wait(
                    {
                        asyncio.create_task(fwd_up_to_down()),
                        asyncio.create_task(fwd_down_to_up()),
                    },
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for t in pending:
                    t.cancel()
        except websockets.WebSocketException as e:
            log.info("upstream ws closed: %s", e)
        finally:
            try:
                await websocket.close()
            except RuntimeError:
                pass

    return router
