from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Annotated
import csv
import io
import zipfile
import json
import tempfile
import shutil

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, require_roles
from app.api.v1.data import UPLOAD_DIR
from app.db.session import get_db
from app.models.data import AccessRequest, DataSet
from app.models.governance import AuditEvent, Backup
from app.models.user import User, UserRole
from app.schemas.governance import (
    AuditEventResponse,
    BackupResponse,
    QualityCheck,
    RetentionUpdate,
)
from app.services.audit import log_audit_event

router = APIRouter(tags=["Аудит и хранение"])
Db = Annotated[AsyncSession, Depends(get_db)]
BACKUP_DIR = Path(__file__).resolve().parents[3] / "backups"


@router.get("/audit", response_model=list[AuditEventResponse])
async def audit_events(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))],
) -> list[AuditEvent]:
    return list((await db.scalars(select(AuditEvent).order_by(AuditEvent.created_at.desc()))).all())


@router.get("/audit/export")
async def export_audit(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))],
):
    events = list((await db.scalars(select(AuditEvent).order_by(AuditEvent.created_at.desc()))).all())
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Действие", "Пользователь", "Набор данных", "Детали", "Время"])
    for event in events:
        writer.writerow([event.id, event.action, event.actor_email, event.data_name or "", event.details, event.created_at.isoformat()])
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="audit-report.csv"'},
    )


@router.get("/audit/ecology")
async def ecology_report(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))],
):
    data_sets = list((await db.scalars(select(DataSet))).all())
    backups = list((await db.scalars(select(Backup))).all())
    upload_bytes = sum(path.stat().st_size for path in UPLOAD_DIR.glob("*") if path.is_file())
    backup_bytes = sum(item.size_bytes for item in backups)
    report = {
        "data_sets": len(data_sets),
        "archived": sum(1 for item in data_sets if item.is_archived),
        "upload_bytes": upload_bytes,
        "backup_bytes": backup_bytes,
        "estimated_monthly_cost_rub": round((upload_bytes + backup_bytes) / 1024**3 * 8.5, 2),
        "estimated_monthly_energy_kwh": round((upload_bytes + backup_bytes) / 1024**4 * 0.9, 4),
    }
    return report


@router.get("/audit/ecology/export")
async def export_ecology_report(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))],
):
    data_sets = list((await db.scalars(select(DataSet))).all())
    backups = list((await db.scalars(select(Backup))).all())
    upload_bytes = sum(path.stat().st_size for path in UPLOAD_DIR.glob("*") if path.is_file())
    backup_bytes = sum(item.size_bytes for item in backups)
    report = {
        "data_sets": len(data_sets),
        "archived": sum(1 for item in data_sets if item.is_archived),
        "upload_bytes": upload_bytes,
        "backup_bytes": backup_bytes,
        "estimated_monthly_cost_rub": round((upload_bytes + backup_bytes) / 1024**3 * 8.5, 2),
        "estimated_monthly_energy_kwh": round((upload_bytes + backup_bytes) / 1024**4 * 0.9, 4),
    }
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Показатель", "Значение"])
    for key, value in report.items():
        writer.writerow([key, value])
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ecology-report.csv"'},
    )


@router.patch("/data/{data_id}/retention")
async def update_retention(
    data_id: int,
    payload: RetentionUpdate,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_STEWARD))],
) -> dict[str, str]:
    data_set = await db.get(DataSet, data_id)
    if data_set is None:
        raise HTTPException(status_code=404, detail="Набор данных не найден")
    data_set.retention_days = payload.retention_days
    data_set.archive_after_days = payload.archive_after_days
    data_set.classification = payload.classification
    await log_audit_event(db, user, "retention_updated", data_id=data_id, data_name=data_set.name, details=f"class={payload.classification}; archive={payload.archive_after_days}d; retention={payload.retention_days}d")
    await db.commit()
    return {"status": "ok"}


@router.post("/data/{data_id}/archive")
async def archive_data(
    data_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_STEWARD, UserRole.STORAGE_ADMIN))],
) -> dict[str, str]:
    data_set = await db.get(DataSet, data_id)
    if data_set is None:
        raise HTTPException(status_code=404, detail="Набор данных не найден")
    data_set.is_archived = True
    data_set.archive_at = datetime.now(timezone.utc)
    await log_audit_event(db, user, "data_archived", data_id=data_id, data_name=data_set.name)
    await db.commit()
    return {"status": "archived"}


@router.post("/data/{data_id}/delete-confirm")
async def confirmed_delete(
    data_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.STORAGE_ADMIN))],
) -> dict[str, str]:
    data_set = await db.get(DataSet, data_id)
    if data_set is None:
        raise HTTPException(status_code=404, detail="Набор данных не найден")
    data_name = data_set.name
    if data_set.file_path:
        file_path = Path(__file__).resolve().parents[3] / data_set.file_path
        if file_path.is_file():
            file_path.unlink()
    await db.execute(delete(AccessRequest).where(AccessRequest.data_id == data_id))
    await db.delete(data_set)
    await db.flush()
    await log_audit_event(db, user, "data_deleted", data_id=data_id, data_name=data_name, details="Confirmed secure deletion")
    await db.commit()
    return {"status": "deleted"}


@router.post("/data/{data_id}/quality-check")
async def quality_check(
    data_id: int,
    payload: QualityCheck,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_STEWARD))],
) -> dict[str, str]:
    data_set = await db.get(DataSet, data_id)
    if data_set is None:
        raise HTTPException(status_code=404, detail="Набор данных не найден")
    action = "duplicate_confirmed" if payload.duplicate_confirmed else "quality_checked"
    await log_audit_event(db, user, action, data_id=data_id, data_name=data_set.name, details=payload.result)
    await db.commit()
    return {"status": "ok"}


@router.post("/lifecycle/process")
async def process_lifecycle(
    db: Db,
    user: Annotated[User, Depends(require_roles(
        UserRole.ADMIN, UserRole.DATA_STEWARD, UserRole.STORAGE_ADMIN
    ))],
) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    data_sets = list((await db.scalars(select(DataSet))).all())
    archived = 0
    expired = 0
    for data_set in data_sets:
        created_at = data_set.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if (
            not data_set.is_archived
            and data_set.archive_after_days
            and (now - created_at).days >= data_set.archive_after_days
        ):
            data_set.is_archived = True
            data_set.archive_at = now
            await log_audit_event(
                db, user, "data_archived", data_id=data_set.id,
                data_name=data_set.name, details="Automatic lifecycle rule"
            )
            archived += 1
        if (
            data_set.retention_days
            and (now - created_at).days >= data_set.retention_days
        ):
            expired += 1
    await db.commit()
    return {"archived": archived, "retention_expired": expired}


def checksum_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@router.post("/backups", response_model=BackupResponse)
async def create_backup(
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.STORAGE_ADMIN))],
    backup_type: str = Query(pattern="^(full|incremental)$"),
) -> Backup:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    threshold = datetime.min.replace(tzinfo=timezone.utc)
    if backup_type == "incremental":
        latest = await db.scalar(
            select(Backup).order_by(Backup.created_at.desc()).limit(1)
        )
        if latest is not None:
            threshold = latest.created_at
            if threshold.tzinfo is None:
                threshold = threshold.replace(tzinfo=timezone.utc)
    files = [
        path for path in UPLOAD_DIR.glob("*")
        if path.is_file()
        and (backup_type == "full" or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) > threshold)
    ]
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    file_name = f"{backup_type}-{timestamp}-{len(files)}files.zip"
    archive_path = BACKUP_DIR / file_name
    manifest = []
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, arcname=path.name)
            manifest.append({
                "name": path.name,
                "sha256": checksum_file(path),
                "size": path.stat().st_size,
            })
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    checksum = checksum_file(archive_path)
    backup = Backup(
        backup_type=backup_type,
        file_name=file_name,
        file_path=str(archive_path.relative_to(BACKUP_DIR.parent)),
        checksum=checksum,
        size_bytes=archive_path.stat().st_size,
        status="created",
        created_by=user.id,
    )
    db.add(backup)
    await db.commit()
    await db.refresh(backup)
    await log_audit_event(
        db, user, "backup_created", details=f"{backup_type}; checksum={checksum}"
    )
    await db.commit()
    return backup


@router.get("/backups", response_model=list[BackupResponse])
async def list_backups(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.STORAGE_ADMIN, UserRole.AUDITOR))],
) -> list[Backup]:
    return list((await db.scalars(select(Backup).order_by(Backup.created_at.desc()))).all())


@router.post("/backups/{backup_id}/verify")
async def verify_backup(
    backup_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.STORAGE_ADMIN))],
) -> dict[str, str]:
    backup = await db.get(Backup, backup_id)
    if backup is None:
        raise HTTPException(status_code=404, detail="Копия не найдена")
    archive_path = BACKUP_DIR.parent / backup.file_path
    if not archive_path.is_file():
        backup.status = "failed"
        backup.verification_details = "Archive file missing"
        await db.commit()
        raise HTTPException(status_code=404, detail="Файл резервной копии отсутствует")
    actual = checksum_file(archive_path)
    if actual != backup.checksum:
        backup.status = "failed"
        backup.verification_details = "Archive checksum mismatch"
        await db.commit()
        raise HTTPException(status_code=422, detail="Контрольная сумма резервной копии не совпадает")
    try:
        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
            if "manifest.json" not in names:
                raise ValueError("manifest missing")
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            for item in manifest:
                if item["name"]:
                    data = archive.read(item["name"])
                    if sha256(data).hexdigest() != item["sha256"]:
                        raise ValueError("file checksum mismatch")
    except (zipfile.BadZipFile, KeyError, ValueError, json.JSONDecodeError) as error:
        backup.status = "failed"
        backup.verification_details = str(error)
        await db.commit()
        raise HTTPException(status_code=422, detail=f"Проверка копии не пройдена: {error}") from None
    backup.status = "verified"
    backup.verified_at = datetime.now(timezone.utc)
    backup.verification_details = "Archive and manifest checksums verified"
    await db.commit()
    await log_audit_event(db, user, "backup_verified", details=f"backup_id={backup_id}")
    await db.commit()
    return {"status": "verified", "checksum": actual}


@router.post("/backups/{backup_id}/restore")
async def restore_backup(
    backup_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.STORAGE_ADMIN))],
) -> dict[str, str]:
    backup = await db.get(Backup, backup_id)
    if backup is None:
        raise HTTPException(status_code=404, detail="Копия не найдена")
    archive_path = BACKUP_DIR.parent / backup.file_path
    if not archive_path.is_file():
        raise HTTPException(status_code=404, detail="Файл резервной копии отсутствует")
    if checksum_file(archive_path) != backup.checksum:
        raise HTTPException(status_code=422, detail="Восстановление запрещено: контрольная сумма не совпадает")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    restored = 0
    with tempfile.TemporaryDirectory(dir=str(BACKUP_DIR)) as temp_dir:
        with zipfile.ZipFile(archive_path) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            for item in manifest:
                name = Path(item["name"]).name
                data = archive.read(item["name"])
                if sha256(data).hexdigest() != item["sha256"]:
                    raise HTTPException(status_code=422, detail=f"Ошибка целостности файла {name}")
                target = Path(temp_dir) / name
                target.write_bytes(data)
                shutil.copy2(target, UPLOAD_DIR / name)
                restored += 1
    backup.status = "restored"
    backup.restored_at = datetime.now(timezone.utc)
    backup.verification_details = f"Restored and verified {restored} file(s)"
    await db.commit()
    await log_audit_event(db, user, "backup_restored", details=f"backup_id={backup_id}; restored={restored}")
    await db.commit()
    return {"status": "restored", "verified_files": str(restored)}
