import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from app.api import research, sources, subnets, telegram
from app.api.deps import require_token
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, get_logger

log = get_logger("fni")
BACKEND_DIR = Path(__file__).resolve().parent.parent


def run_migrations(url: str) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    if s.run_migrations_on_startup:
        run_migrations(s.database_url)
    from app.db.session import get_sessionmaker
    from app.telegram.participants import seed_participants
    from app.telegram.store import purge_expired

    def _startup_db() -> None:
        with get_sessionmaker()() as db:
            seed_participants(db)
            purge_expired(db)

    def _purge() -> None:
        with get_sessionmaker()() as db:
            purge_expired(db)

    async def _purge_loop() -> None:
        while True:
            await asyncio.sleep(s.purge_interval_seconds)
            try:
                await run_in_threadpool(_purge)
            except Exception:
                log.exception("purge_failed")

    await run_in_threadpool(_startup_db)
    log.info("startup", extra={"github_authenticated": bool(s.github_token)})
    task = asyncio.create_task(_purge_loop())
    try:
        yield
    finally:
        task.cancel()


def create_app() -> FastAPI:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    app = FastAPI(title="FNI - Find New Ideas", version="0.1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_methods=["*"], allow_headers=["*"])
    install_error_handlers(app)

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        rid = uuid.uuid4().hex[:12]
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        log.info(
            "request",
            extra={"request_id": rid, "method": request.method, "path": request.url.path,
                   "status": response.status_code, "ms": round((time.perf_counter() - start) * 1000, 1)},
        )
        return response

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok", "github_authenticated": bool(get_settings().github_token)}

    app.include_router(subnets.router, prefix="/api", dependencies=[Depends(require_token)])
    app.include_router(telegram.router, prefix="/api", dependencies=[Depends(require_token)])
    app.include_router(research.router, prefix="/api", dependencies=[Depends(require_token)])
    app.include_router(sources.router, prefix="/api", dependencies=[Depends(require_token)])
    return app


app = create_app()
