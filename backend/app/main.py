"""FastAPI entry point for Twiggy Genie."""

import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.chat_routes import router as chat_router
from app.api.routes import router as api_router
from app.core.config import get_settings
from app.core.errors import TwiggyError
from app.core.logging import configure_logging, new_request_id, request_id_var
from app.db.session import check_db_connection
from app.llm.router import get_llm_router
from app.mcp.server import create_mcp_asgi_app, mcp_server

configure_logging()
logger = logging.getLogger(__name__)


class _NormalizeMcpPathMiddleware:
    """Rewrite exact `/mcp` to `/mcp/` so all HTTP methods hit the MCP mount with zero redirect."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") == "/mcp":
            scope = dict(scope)
            scope["path"] = "/mcp/"
            if "raw_path" in scope:
                scope["raw_path"] = b"/mcp/"
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    mcp_app = create_mcp_asgi_app()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        get_llm_router().log_active_chain()
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="Twiggy Genie",
        version="0.2.0",
        description="Order food from any AI assistant, over MCP.",
        lifespan=lifespan,
    )

    @app.exception_handler(TwiggyError)
    async def twiggy_error_handler(request: Request, exc: TwiggyError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_payload())

    @app.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or new_request_id()
        token = request_id_var.set(req_id)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            duration_ms = (time.perf_counter() - start) * 1000
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = req_id
        logger.info(
            "%s %s -> %s (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    @app.api_route("/healthz", methods=["GET", "HEAD"], tags=["system"])
    async def healthz() -> dict[str, str]:
        """Liveness check. Must NEVER query the database so Neon can sleep."""
        return {
            "status": "ok",
            "service": "twiggy-genie",
            "commit": os.getenv("RENDER_GIT_COMMIT", "unknown") or "unknown",
        }

    @app.get("/api/status", tags=["system"])
    async def api_status() -> JSONResponse:
        """Readiness check that reports config and optional DB connectivity."""
        settings = get_settings()
        if not settings.normalized_database_url:
            return JSONResponse(
                status_code=200,
                content={"status": "degraded", "db": "unconfigured"},
            )
        try:
            ok = check_db_connection()
            return JSONResponse(
                status_code=200 if ok else 503,
                content={"status": "ok" if ok else "error", "db": "connected" if ok else "failed"},
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Database connectivity check failed: %s", type(exc).__name__)
            return JSONResponse(
                status_code=503,
                content={"status": "error", "db": "unreachable"},
            )

    app.include_router(api_router)
    app.include_router(chat_router)
    app.mount("/mcp", mcp_app)

    # Single-origin static serving for the built React app (web/dist).
    # SPA fallback explicitly NEVER shadows /api, /mcp, or /healthz.
    dist_dir = Path(__file__).resolve().parents[2] / "web" / "dist"
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    app.add_middleware(_NormalizeMcpPathMiddleware)

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa_fallback(full_path: str) -> Response:
        if (
            full_path == "healthz"
            or full_path.startswith("api/")
            or full_path == "api"
            or full_path.startswith("mcp/")
            or full_path == "mcp"
        ):
            raise HTTPException(status_code=404, detail="Not Found")
        if dist_dir.is_dir():
            candidate = (dist_dir / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and str(candidate).startswith(str(dist_dir.resolve()))
            ):
                return FileResponse(str(candidate))
            index_file = dist_dir / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file))
        raise HTTPException(status_code=404, detail="Frontend build not found")

    return app


app = create_app()
