from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from sqlalchemy import select, text

from app.api.v1.auth import router as auth_router
from app.api.v1.data import router as data_router
from app.api.v1.governance import process_lifecycle, router as governance_router
from app.api.v1.profile import router as profile_router
from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.models.user import User, UserRole


async def seed_admin() -> None:
    settings = get_settings()
    async with SessionLocal() as db:
        admin_email = settings.admin_email.lower()
        admin = await db.scalar(select(User).where(User.email == admin_email))
        if admin is None:
            db.add(
                User(
                    email=admin_email,
                    password_hash=hash_password(settings.admin_password),
                    role=UserRole.ADMIN,
                )
            )
            await db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.execute(text("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'auditor'"))
        await connection.execute(text("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'data_steward'"))
        await connection.execute(text("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'storage_admin'"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS retention_days INTEGER"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS archive_after_days INTEGER"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS classification VARCHAR(50) NOT NULL DEFAULT 'internal'"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS is_archived BOOLEAN NOT NULL DEFAULT FALSE"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS archive_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS deletion_confirmed_by INTEGER"))
        await connection.execute(text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS deletion_confirmed_at TIMESTAMPTZ"))
        await connection.execute(
            text(
                "ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS "
                "data_type VARCHAR(20) NOT NULL DEFAULT 'other'"
            )
        )
        await connection.execute(
            text(
                "ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS "
                "file_name VARCHAR(255)"
            )
        )
        await connection.execute(
            text(
                "ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS "
                "file_path VARCHAR(500)"
            )
        )
    await seed_admin()
    async with SessionLocal() as db:
        admin = await db.scalar(select(User).where(User.role == UserRole.ADMIN))
        if admin is not None:
            await process_lifecycle(db, admin)
    yield
    await engine.dispose()


app = FastAPI(
    title="Logistics Data Access API",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(data_router, prefix="/api/v1")
app.include_router(profile_router, prefix="/api/v1")
app.include_router(governance_router, prefix="/api/v1")

static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=static_dir), name="static")


@app.get("/", include_in_schema=False)
async def frontend() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/health", tags=["Служебные"])
async def health() -> dict[str, str]:
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        await redis.ping()
    finally:
        await redis.aclose()
    return {"status": "ok"}
