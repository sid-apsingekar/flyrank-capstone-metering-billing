"""FastAPI application factory, lifespan management, and global error handlers."""

import asyncio
from contextlib import asynccontextmanager, suppress
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.api.routes import router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.jobs.rollup_job import background_rollup_loop
from app.repositories import tenant_repo
from app.services.exceptions import AppError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Ensure plan seed rows exist and manage the background rollup worker."""
    settings_provider = app.dependency_overrides.get(get_settings, get_settings)
    settings = settings_provider()
    configure_logging(settings.log_level)

    with get_session_factory()() as db:
        tenant_repo.ensure_plans_exist(db)
        db.commit()

    stop_event = asyncio.Event()
    worker_task: asyncio.Task[None] | None = None
    if settings.enable_background_worker:
        worker_task = asyncio.create_task(
            background_rollup_loop(get_session_factory(), settings, stop_event)
        )

    try:
        yield
    finally:
        if worker_task is not None:
            stop_event.set()
            worker_task.cancel()
            with suppress(asyncio.CancelledError):
                await worker_task


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Idempotent usage metering, quota enforcement, AI-token cost math, and Stripe billing sync.",
        lifespan=lifespan,
    )
    app.include_router(router)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        body = {"error": exc.error_code, "message": exc.message, **exc.details}
        return JSONResponse(status_code=exc.status_code, content=body, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "Invalid value"),
                "type": err.get("type", "validation_error"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": "validation_error",
                "message": "Request validation failed.",
                "details": errors,
            },
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(_request: Request, _exc: IntegrityError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "error": "conflict",
                "message": "Database uniqueness constraint violated.",
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "error": "internal_server_error",
                "message": "An unexpected internal error occurred.",
            },
        )

    return app


app = create_app()
