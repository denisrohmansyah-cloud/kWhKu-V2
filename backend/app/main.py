import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_influx
from app.api.v1.health import health_check
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.logging import setup_logging
from app.db.influx import InfluxBackendProtocol
from app.db.postgres import get_db
from app.services.scheduler_service import watchdog_loop

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.app_debug)
    logger.info("Starting %s v%s (%s)", settings.app_name, settings.app_version, settings.app_env)

    stop_event = asyncio.Event()
    watchdog_task = None
    if settings.enable_background_scheduler:
        watchdog_task = asyncio.create_task(watchdog_loop(settings, stop_event))

    try:
        yield
    finally:
        stop_event.set()
        if watchdog_task is not None:
            watchdog_task.cancel()
            try:
                await watchdog_task
            except asyncio.CancelledError:
                pass


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "message": str(exc.detail),
                "error": {"code": f"HTTP_{exc.status_code}", "message": str(exc.detail)},
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "message": "Validasi input gagal.",
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Validasi input gagal.",
                    "details": jsonable_encoder(exc.errors()),
                },
            },
        )

    @app.get("/health", tags=["Health"])
    def root_health(
        db: Session = Depends(get_db),
        influx: InfluxBackendProtocol = Depends(get_influx),
        cfg: Settings = Depends(get_settings),
    ):
        return health_check(db=db, influx=influx, settings=cfg)

    app.include_router(api_router)
    return app


app = create_app()
