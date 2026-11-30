import asyncio
from contextlib import asynccontextmanager, suppress
from os import getenv
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse

from app.config import BACKEND_DIR, Settings
from app.db import make_engine
from app.modules.auth_rbac import admin, customer, owner, pos
from app.modules.kds_realtime import routes as kds
from app.modules.menu_catalog import routes as menu
from app.modules.order_pricing_engine import routes as orders
from app.modules.payment_webhooks import webhooks
from app.modules.voice_pipeline import routes as voice
from app.modules.voice_pipeline.persistence import configure_voice_logging
from app.modules.voice_pipeline.providers import MockVoice, SarvamVoice

ERROR_CODES = {
    401: "INVALID_CREDENTIALS",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "INVALID_INPUT",
    429: "RATE_LIMITED",
    503: "SERVICE_UNAVAILABLE",
}


def create_app(settings: Settings | None = None, *, frontend_dir: Path | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    allowed_origins = settings.cors_origins()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.validate_auth_settings()
        live_voice = settings.voice_provider == "sarvam"
        if live_voice and not (
            settings.sarvam_api_key.get_secret_value() and settings.sarvam_audio_retention_verified
        ):
            raise ValueError("Sarvam voice requires an API key and verified audio retention settings")
        engine = make_engine(settings.database_url)
        configure_voice_logging()
        app.state.session_factory = sessionmaker(engine, expire_on_commit=False)
        try:
            async with httpx.AsyncClient(timeout=3.0, follow_redirects=False) as transport:
                app.state.voice = (
                    SarvamVoice(settings.sarvam_api_key.get_secret_value(), transport) if live_voice else MockVoice()
                )
                maintenance = asyncio.create_task(voice.voice_maintenance(app.state.session_factory))
                try:
                    yield
                finally:
                    maintenance.cancel()
                    with suppress(asyncio.CancelledError):
                        await maintenance
        finally:
            engine.dispose()

    app = FastAPI(title="SkipQ", lifespan=lifespan)
    app.state.settings = settings
    app.state.allowed_origins = frozenset(allowed_origins)
    app.add_middleware(
        CORSMiddleware, allow_origins=allowed_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-SkipQ-CSRF", "Idempotency-Key", "If-None-Match"],
        expose_headers=["X-Request-ID", "ETag"],
    )

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        request.state.request_id = uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def request_error(request: Request, error: HTTPException):
        return JSONResponse(
            status_code=error.status_code, headers=error.headers,
            content={
                "code": getattr(error, "error_code", ERROR_CODES.get(error.status_code, "REQUEST_FAILED")),
                "message": error.detail,
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _error: RequestValidationError):
        # Validation errors can otherwise echo submitted passwords, PINs, and keys.
        return JSONResponse(
            status_code=422,
            content={
                "code": "INVALID_INPUT", "message": "Invalid request input",
                "request_id": request.state.request_id,
            },
        )

    @app.get("/healthz", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    for router in (owner.router, admin.router, pos.router, customer.router, menu.router, orders.router, webhooks.router, voice.router, kds.router):
        app.include_router(router)

    if frontend_dir is not None:
        index = frontend_dir / "index.html"
        if not index.is_file():
            raise RuntimeError("The hosted mode requires a built frontend.")
        app.mount("/assets", StaticFiles(directory=frontend_dir / "assets"), name="frontend-assets")

        @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/admin", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/admin/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/pos", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/pos/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        @app.api_route("/order/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        def frontend():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


app = create_app(frontend_dir=BACKEND_DIR.parent / "frontend" / "dist" if getenv("SKIPQ_SERVE_FRONTEND") == "1" else None)
