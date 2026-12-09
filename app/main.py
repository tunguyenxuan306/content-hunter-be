from fastapi import FastAPI
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi import HTTPException
from redis import Redis
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from .core.config import settings
from .db import engine
from .core.limiter import limiter
from .api.auth import router as auth_router
from .api.sources import router as sources_router
from .api.posts import router as posts_router
from .api.scheduler import router as scheduler_router, publishing_router
from .api.posts import approval_router
from .api.media import router as media_router
from .api.dashboard import router as dashboard_router
from .api.facebook import router as facebook_router
from .api.notifications import router as notifications_router
from .api.brands import router as brands_router
from .api.automation import router as automation_router

app = FastAPI(title=settings.app_name, version="0.1.0")
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(HTTPException)
async def structured_http_error(request: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, (str, dict, list)) else "Request failed"
    code = detail.get("code", "http_error") if isinstance(detail, dict) else "http_error"
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": code, "message": detail, "status": exc.status_code}},
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def structured_validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "validation_error", "message": exc.errors(), "status": 422}},
    )
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(sources_router)
app.include_router(posts_router)
app.include_router(scheduler_router)
app.include_router(publishing_router)
app.include_router(approval_router)
app.include_router(media_router)
app.include_router(dashboard_router)
app.include_router(facebook_router)
app.include_router(notifications_router)
app.include_router(brands_router)
app.include_router(automation_router)


@app.get("/api/health")
def health():
    database_ready = False
    redis_ready = False
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            inspector = inspect(connection)
            if not inspector.has_table("alembic_version") or not inspector.has_table("users"):
                raise RuntimeError("Database migrations are not initialized")
            if engine.dialect.name != "postgresql":
                raise RuntimeError("Database is not PostgreSQL")
            database_ready = True
    except (SQLAlchemyError, RuntimeError):
        pass
    redis_client = None
    try:
        redis_client = Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=0.75,
            socket_timeout=0.75,
        )
        redis_ready = bool(redis_client.ping())
    except Exception:
        redis_ready = False
    finally:
        if redis_client is not None:
            try:
                redis_client.close()
            except Exception:
                pass

    production = settings.environment.lower() in {"prod", "production"}
    if not database_ready or (production and not redis_ready):
        return JSONResponse(
            status_code=503,
            content={
                "status": "error",
                "environment": settings.environment,
                "database": "ready" if database_ready else "unavailable_or_uninitialized",
                "database_type": "postgresql",
                "database_connected": database_ready,
                "redis_connected": redis_ready,
            },
        )
    return {
        "status": "ok",
        "environment": settings.environment,
        "database": "ready",
        "database_type": "postgresql",
        "database_connected": database_ready,
        "redis_connected": redis_ready,
    }
