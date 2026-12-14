from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from sqlalchemy import select, text
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.auth import router as auth_router
from app.api.v1.data import router as data_router
from app.api.v1.governance import process_lifecycle, router as governance_router
from app.api.v1.profile import router as profile_router
from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.models.data import DataSet
from app.models.user import User, UserRole
from app.services.inventory import metadata_for_bytes, metadata_for_file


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


async def backfill_inventory_metadata() -> None:
    app_root = Path(__file__).parent
    async with SessionLocal() as db:
        data_sets = list((await db.scalars(select(DataSet))).all())
        changed = False
        for data_set in data_sets:
            if data_set.checksum_sha256 is not None:
                continue
            file_path = app_root / data_set.file_path if data_set.file_path else None
            if file_path and file_path.is_file():
                metadata = metadata_for_file(file_path)
            elif data_set.file_path:
                data_set.size_bytes = 0
                data_set.checksum_sha256 = None
                data_set.source_created_at = None
                data_set.modified_at = data_set.created_at
                changed = True
                continue
            else:
                metadata = metadata_for_bytes(
                    data_set.content.encode("utf-8"), data_set.created_at
                )
            data_set.size_bytes = metadata["size_bytes"]
            data_set.checksum_sha256 = metadata["checksum_sha256"]
            data_set.source_created_at = metadata["source_created_at"]
            data_set.modified_at = metadata["modified_at"]
            changed = True
        if changed:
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
        await connection.execute(
            text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS source_path VARCHAR(1000)")
        )
        await connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_data_sets_source_path "
                "ON data_sets (source_path) WHERE source_path IS NOT NULL"
            )
        )
        await connection.execute(
            text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS size_bytes INTEGER NOT NULL DEFAULT 0")
        )
        await connection.execute(text("ALTER TABLE data_sets ALTER COLUMN size_bytes TYPE BIGINT"))
        await connection.execute(
            text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS checksum_sha256 VARCHAR(64)")
        )
        await connection.execute(
            text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS source_created_at TIMESTAMPTZ")
        )
        await connection.execute(
            text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS modified_at TIMESTAMPTZ")
        )
        await connection.execute(
            text("ALTER TABLE data_sets ADD COLUMN IF NOT EXISTS last_accessed_at TIMESTAMPTZ")
        )
        await connection.execute(
            text("ALTER TABLE access_requests ADD COLUMN IF NOT EXISTS responded_at TIMESTAMPTZ")
        )
        await connection.execute(
            text("ALTER TABLE access_requests ADD COLUMN IF NOT EXISTS first_accessed_at TIMESTAMPTZ")
        )
        await connection.execute(
            text(
                "ALTER TABLE access_requests ADD COLUMN IF NOT EXISTS "
                "responded_by_id INTEGER REFERENCES users(id)"
            )
        )
        await connection.execute(
            text(
                "ALTER TABLE access_requests ADD COLUMN IF NOT EXISTS "
                "requested_duration_minutes INTEGER"
            )
        )
        await connection.execute(
            text(
                "UPDATE access_requests SET requested_duration_minutes = "
                "GREATEST(1, CEIL(EXTRACT(EPOCH FROM (access_until - created_at)) / 60)::INTEGER) "
                "WHERE requested_duration_minutes IS NULL AND access_until IS NOT NULL"
            )
        )
        await connection.execute(
            text("ALTER TABLE access_requests ALTER COLUMN access_until DROP NOT NULL")
        )
        await connection.execute(
            text("ALTER TABLE backups ADD COLUMN IF NOT EXISTS parent_backup_id INTEGER REFERENCES backups(id)")
        )
        await connection.execute(text("ALTER TABLE backups ALTER COLUMN size_bytes TYPE BIGINT"))
    await backfill_inventory_metadata()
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


@app.exception_handler(StarletteHTTPException)
async def handle_http_error(
    request: Request,
    error: StarletteHTTPException,
) -> FileResponse | JSONResponse:
    accepts_html = "text/html" in request.headers.get("accept", "")
    if error.status_code in (403, 404) and (
        not request.url.path.startswith("/api/") or accepts_html
    ):
        page_name = "403.html" if error.status_code == 403 else "404.html"
        return FileResponse(static_dir / page_name, status_code=error.status_code)
    return JSONResponse(
        {"detail": error.detail},
        status_code=error.status_code,
        headers=error.headers,
    )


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
