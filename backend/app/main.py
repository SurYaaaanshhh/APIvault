import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import sentry_sdk
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from sqlmodel import Session, SQLModel
from starlette.requests import Request
from starlette.responses import Response

from app.api.main import api_router
from app.core.config import settings
from app.core.db import engine, init_db
from app.mcp_server import mcp, mcp_app

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    async with mcp.session_manager.run():
        for attempt in range(1, 6):
            try:
                SQLModel.metadata.create_all(engine)
                with Session(engine) as session:
                    init_db(session)
                logger.info(
                    "Database tables and initial data successfully verified/created."
                )
                break
            except Exception as e:
                logger.warning(f"Database connection attempt {attempt}/5 failed: {e}")
                if attempt < 5:
                    time.sleep(2)
                else:
                    logger.error("Failed to initialize database tables after 5 attempts.")
        yield


def custom_generate_unique_id(route: APIRoute) -> str:
    return f"{route.tags[0]}-{route.name}"


if settings.SENTRY_DSN and settings.ENVIRONMENT != "local":
    sentry_sdk.init(dsn=str(settings.SENTRY_DSN), enable_tracing=True)

app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    generate_unique_id_function=custom_generate_unique_id,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.all_cors_origins,
    allow_origin_regex=r"https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_V1_STR)


@app.middleware("http")
async def security_headers_and_ai_rate_limit(request: Request, call_next):
    if request.url.path.startswith(f"{settings.API_V1_STR}/ai"):
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()
        window_start = getattr(app.state, "ai_rate_window_start", now)
        if now - window_start >= 60:
            app.state.ai_rate_window_start = now
            app.state.ai_rate_counts = {}
        counts = getattr(app.state, "ai_rate_counts", {})
        count = counts.get(client_ip, 0) + 1
        counts[client_ip] = count
        app.state.ai_rate_counts = counts
        if count > settings.AI_RATE_LIMIT_PER_MINUTE:
            return Response(
                content='{"detail":"AI rate limit exceeded"}',
                status_code=429,
                media_type="application/json",
            )
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    return response

app.mount("/mcp", mcp_app)
