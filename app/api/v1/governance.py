from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Annotated, TypeAlias
from uuid import uuid4
import csv
import io
import zipfile
import json
import tempfile
import shutil
from app.api.v1.data import (
    UPLOAD_DIR,
    resolve_stored_file_path,
)

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import require_roles
from app.api.v1.data import UPLOAD_DIR
from app.db.session import get_db
from app.models.data import AccessRequest, DataSet, RequestStatus
from app.models.governance import AuditEvent, Backup, StorageParameters
from app.models.user import User, UserRole
from app.schemas.governance import (
    AuditEventResponse,
    BackupResponse,
    QualityCheck,
    RetentionUpdate,
    StorageParametersUpdate,
)
from app.services.audit import log_audit_event
from app.services.access_metrics import calculate_access_metrics
from app.services.inventory import metadata_for_file, redundancy_report

router = APIRouter(tags=["Аудит и хранение"])
Db: TypeAlias = Annotated[AsyncSession, Depends(get_db)]
BACKUP_DIR = Path(__file__).resolve().parents[3] / "backups"
DATA_ROOT = Path(__file__).resolve().parents[3]
AUDIT_ACTION_LABELS = {
    "data_created": "Создание набора данных",
    "data_updated": "Изменение набора данных",
    "data_viewed": "Просмотр данных",
    "data_downloaded": "Скачивание данных",
    "access_requested": "Запрос доступа",
    "access_granted": "Предоставление доступа",
    "access_rejected": "Отклонение запроса",
    "access_expired": "Истечение доступа",
    "data_archived": "Архивация данных",
    "data_deleted": "Удаление данных",
    "backup_created": "Создание резервной копии",
    "backup_verified": "Проверка резервной копии",
    "backup_restored": "Восстановление резервной копии",
    "quality_checked": "Проверка качества",
    "duplicate_confirmed": "Подтверждение дубликата",
    "retention_updated": "Изменение правил хранения",
    "user_created": "Создание пользователя",
    "user_deleted": "Удаление пользователя",
}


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
        writer.writerow([
            event.id,
            AUDIT_ACTION_LABELS.get(event.action, event.action),
            event.actor_email,
            event.data_name or "",
            event.details,
            event.created_at.isoformat(),
        ])
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="audit-report.csv"'},
    )


@router.get("/statistics")
async def statistics(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))],
    days: int = Query(default=30, ge=1, le=3650),
) -> dict[str, object]:
    data_sets = list((await db.scalars(select(DataSet))).all())
    access_requests = list((await db.scalars(select(AccessRequest))).all())
    types = Counter(str(item.data_type) for item in data_sets)
    type_sizes: dict[str, int] = defaultdict(int)
    for data_set in data_sets:
        type_sizes[str(data_set.data_type)] += data_set.size_bytes
    access_metrics = calculate_access_metrics(access_requests, days)
    return {
        "users_count": await db.scalar(select(func.count(User.id))) or 0,
        "data_sets_count": len(data_sets),
        "total_size_bytes": sum(item.size_bytes for item in data_sets),
        "data_types": {
            data_type: {"count": count, "size_bytes": type_sizes[data_type]}
            for data_type, count in types.items()
        },
        **access_metrics,
    }


async def build_ecology_report(db: AsyncSession) -> dict[str, object]:
    data_sets = list((await db.scalars(select(DataSet))).all())
    backups = list((await db.scalars(select(Backup))).all())
    parameters = await db.get(StorageParameters, 1)
    inventory = redundancy_report(data_sets, inactive_days=90)
    data_bytes = sum(item.size_bytes for item in data_sets)
    backup_bytes = sum(item.size_bytes for item in backups)
    total_bytes = data_bytes + backup_bytes
    cost_rate = parameters.cost_rub_per_gib_month if parameters else None
    energy_rate = parameters.energy_kwh_per_tib_month if parameters else None

    def cost_for(size_bytes: int) -> float | None:
        return round(size_bytes / 1024**3 * cost_rate, 2) if cost_rate is not None else None

    def energy_for(size_bytes: int) -> float | None:
        return round(size_bytes / 1024**4 * energy_rate, 4) if energy_rate is not None else None

    redundant_bytes = int(inventory["duplicate_bytes"])
    inactive_bytes = int(inventory["inactive_bytes"])
    return {
        "data_sets": len(data_sets),
        "users": await db.scalar(select(func.count(User.id))) or 0,
        "archived": sum(1 for item in data_sets if item.is_archived),
        "data_bytes": data_bytes,
        "backup_bytes": backup_bytes,
        "total_bytes": total_bytes,
        "duplicate_bytes": redundant_bytes,
        "inactive_bytes": inactive_bytes,
        "estimated_monthly_cost_rub": cost_for(total_bytes),
        "estimated_monthly_energy_kwh": energy_for(total_bytes),
        "duplicate_monthly_cost_rub": cost_for(redundant_bytes),
        "duplicate_monthly_energy_kwh": energy_for(redundant_bytes),
        "inactive_monthly_cost_rub": cost_for(inactive_bytes),
        "inactive_monthly_energy_kwh": energy_for(inactive_bytes),
        "parameters_configured": cost_rate is not None and energy_rate is not None,
        "parameters_source": parameters.source if parameters else None,
        "storage_parameters": {
            "cost_rub_per_gib_month": cost_rate,
            "energy_kwh_per_tib_month": energy_rate,
            "source": parameters.source if parameters else None,
        },
        "duplicate_groups": inventory["duplicate_groups"],
        "version_groups": inventory["version_groups"],
        "inactive_candidates": inventory["inactive_candidates"],
    }


@router.get("/audit/ecology")
async def ecology_report(
    db: Db,
    _: Annotated[
        User,
        Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR, UserRole.STORAGE_ADMIN)),
    ],
) -> dict[str, object]:
    return await build_ecology_report(db)


@router.get("/audit/ecology/export")
async def export_ecology_report(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR))],
):
    report = await build_ecology_report(db)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Показатель", "Значение"])
    for key, value in report.items():
        if not isinstance(value, (dict, list)):
            writer.writerow([key, value if value is not None else "не задано"])
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="ecology-report.csv"'},
    )


@router.get("/settings/storage")
async def get_storage_parameters(
    db: Db,
    _: Annotated[
        User,
        Depends(require_roles(UserRole.ADMIN, UserRole.AUDITOR, UserRole.STORAGE_ADMIN)),
    ],
) -> dict[str, object]:
    parameters = await db.get(StorageParameters, 1)
    return {
        "cost_rub_per_gib_month": parameters.cost_rub_per_gib_month if parameters else None,
        "energy_kwh_per_tib_month": parameters.energy_kwh_per_tib_month if parameters else None,
        "source": parameters.source if parameters else None,
    }


@router.patch("/settings/storage")
async def update_storage_parameters(
    payload: StorageParametersUpdate,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> dict[str, str]:
    parameters = await db.get(StorageParameters, 1)
    if parameters is None:
        parameters = StorageParameters(id=1)
        db.add(parameters)
    parameters.cost_rub_per_gib_month = payload.cost_rub_per_gib_month
    parameters.energy_kwh_per_tib_month = payload.energy_kwh_per_tib_month
    parameters.source = payload.source
    parameters.updated_by = user.id
    await db.commit()
    return {"status": "ok"}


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
    file_path = resolve_stored_file_path(data_set.file_path)
    await db.execute(delete(AccessRequest).where(AccessRequest.data_id == data_id))
    await db.execute(
        update(AuditEvent).where(AuditEvent.data_id == data_id).values(data_id=None)
    )
    await log_audit_event(
        db, user, "data_deleted", data_name=data_name, details="Confirmed secure deletion"
    )
    await db.delete(data_set)
    await db.commit()
    if file_path and file_path.is_file():
        file_path.unlink()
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


SNAPSHOT_MODELS = (DataSet, AccessRequest, AuditEvent, StorageParameters)
SNAPSHOT_DATETIME_FIELDS = {
    "created_at",
    "modified_at",
    "last_accessed_at",
    "source_created_at",
    "archive_at",
    "access_until",
    "responded_at",
    "first_accessed_at",
    "updated_at",
}


async def create_database_snapshot(db: AsyncSession) -> bytes:
    snapshot: dict[str, list[dict[str, object]]] = {}
    for model in SNAPSHOT_MODELS:
        rows = list((await db.scalars(select(model))).all())
        snapshot[model.__tablename__] = [
            {
                column.name: (
                    value.isoformat() if isinstance(value, datetime) else value
                )
                for column in model.__table__.columns
                if (value := getattr(row, column.name)) is not None
                or column.nullable
            }
            for row in rows
        ]
    return json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def safe_backup_path(backup: Backup) -> Path:
    path = (DATA_ROOT / backup.file_path).resolve()
    if not path.is_relative_to(BACKUP_DIR.resolve()):
        raise HTTPException(status_code=422, detail="Недопустимый путь резервной копии")
    return path


def read_backup_manifest(backup: Backup) -> dict[str, object]:
    archive_path = safe_backup_path(backup)
    if not archive_path.is_file():
        raise HTTPException(status_code=404, detail="Файл резервной копии отсутствует")
    if checksum_file(archive_path) != backup.checksum:
        raise HTTPException(status_code=422, detail="Контрольная сумма резервной копии не совпадает")
    try:
        with zipfile.ZipFile(archive_path) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=422, detail=f"Некорректная резервная копия: {error}") from None
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise HTTPException(status_code=422, detail="Неподдерживаемый формат резервной копии")
    return manifest


def validate_archive_entry_name(name: object) -> str:
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise HTTPException(status_code=422, detail="Резервная копия содержит недопустимое имя файла")
    if name in {"manifest.json", "database.json"}:
        raise HTTPException(status_code=422, detail="Резервная копия содержит зарезервированное имя")
    return name


async def restore_database_snapshot(db: AsyncSession, snapshot: object) -> None:
    if not isinstance(snapshot, dict):
        raise HTTPException(status_code=422, detail="В копии отсутствуют метаданные базы данных")
    for model in (AuditEvent, AccessRequest, DataSet, StorageParameters):
        await db.execute(delete(model))
    for model in SNAPSHOT_MODELS:
        rows = snapshot.get(model.__tablename__)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise HTTPException(status_code=422, detail="Повреждён снимок базы данных")
        restored_rows: list[dict[str, object]] = []
        for row in rows:
            restored_row: dict[str, object] = {}
            for column in model.__table__.columns:
                if column.name not in row:
                    if not column.nullable and column.server_default is None and column.default is None:
                        raise HTTPException(status_code=422, detail="В снимке отсутствует обязательное поле")
                    continue
                value = row[column.name]
                if value is not None and column.name in SNAPSHOT_DATETIME_FIELDS:
                    if not isinstance(value, str):
                        raise HTTPException(status_code=422, detail="Некорректная дата в снимке базы данных")
                    value = datetime.fromisoformat(value)
                elif value is not None and model is AccessRequest and column.name == "status":
                    if not isinstance(value, str):
                        raise HTTPException(status_code=422, detail="Некорректный статус заявки в снимке")
                    value = RequestStatus(value)
                restored_row[column.name] = value
            restored_rows.append(restored_row)
        if restored_rows:
            await db.execute(model.__table__.insert(), restored_rows)
    for table_name in ("data_sets", "access_requests", "audit_events"):
        await db.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), "
                f"EXISTS (SELECT 1 FROM {table_name}))"
            )
        )


@router.post("/backups", response_model=BackupResponse)
async def create_backup(
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.STORAGE_ADMIN))],
    backup_type: str = Query(pattern="^(full|incremental)$"),
) -> Backup:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    latest = await db.scalar(select(Backup).order_by(Backup.created_at.desc()).limit(1))
    if backup_type == "incremental" and latest is None:
        raise HTTPException(status_code=409, detail="Сначала создайте полную резервную копию")
    previous_state: dict[str, str] = {}
    if backup_type == "incremental":
        previous_manifest = read_backup_manifest(latest)
        state = previous_manifest.get("files_state")
        if not isinstance(state, dict) or previous_manifest.get("schema_version") != 1:
            raise HTTPException(status_code=409, detail="Невозможно продолжить цепочку копий; создайте полную копию")
        previous_state = {validate_archive_entry_name(name): str(digest) for name, digest in state.items()}

    current_files = {path.name: path for path in UPLOAD_DIR.iterdir() if path.is_file()}
    current_state = {
        name: str(metadata_for_file(path)["checksum_sha256"])
        for name, path in current_files.items()
    }
    changed_names = [
        name for name, digest in current_state.items()
        if backup_type == "full" or previous_state.get(name) != digest
    ]
    deleted_names = sorted(set(previous_state) - set(current_state))
    database_snapshot = await create_database_snapshot(db)
    manifest: dict[str, object] = {
        "schema_version": 1,
        "backup_type": backup_type,
        "parent_backup_id": latest.id if backup_type == "incremental" and latest else None,
        "files": [
            {
                "name": name,
                "sha256": current_state[name],
                "size": current_files[name].stat().st_size,
            }
            for name in changed_names
        ],
        "files_state": current_state,
        "deleted_files": deleted_names,
        "database_sha256": sha256(database_snapshot).hexdigest(),
    }
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    file_name = f"{backup_type}-{timestamp}-{uuid4().hex[:8]}.zip"
    archive_path = BACKUP_DIR / file_name
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("database.json", database_snapshot)
        for name in changed_names:
            archive.write(current_files[name], arcname=name)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    checksum = checksum_file(archive_path)
    backup = Backup(
        backup_type=backup_type,
        file_name=file_name,
        file_path=str(archive_path.relative_to(BACKUP_DIR.parent)),
        checksum=checksum,
        size_bytes=archive_path.stat().st_size,
        parent_backup_id=latest.id if backup_type == "incremental" and latest else None,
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
    archive_path = safe_backup_path(backup)
    actual = checksum_file(archive_path) if archive_path.is_file() else ""
    try:
        manifest = read_backup_manifest(backup)
        with zipfile.ZipFile(archive_path) as archive:
            database_snapshot = archive.read("database.json")
            if sha256(database_snapshot).hexdigest() != manifest.get("database_sha256"):
                raise ValueError("database snapshot checksum mismatch")
            files = manifest.get("files")
            if not isinstance(files, list):
                raise ValueError("files manifest missing")
            for item in files:
                if not isinstance(item, dict):
                    raise ValueError("invalid file entry")
                name = validate_archive_entry_name(item.get("name"))
                if sha256(archive.read(name)).hexdigest() != item.get("sha256"):
                    raise ValueError(f"file checksum mismatch: {name}")
            state = manifest.get("files_state")
            if not isinstance(state, dict):
                raise ValueError("file state missing")
            for name, digest in state.items():
                validate_archive_entry_name(name)
                if not isinstance(digest, str) or len(digest) != 64:
                    raise ValueError("invalid file state checksum")
    except (zipfile.BadZipFile, KeyError, ValueError, json.JSONDecodeError, HTTPException) as error:
        backup.status = "failed"
        backup.verification_details = str(error)
        await db.commit()
        if isinstance(error, HTTPException):
            raise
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
    chain = [backup]
    while chain[-1].backup_type != "full":
        parent_id = chain[-1].parent_backup_id
        if parent_id is None:
            raise HTTPException(status_code=409, detail="Для инкрементальной копии не найдена полная база")
        parent = await db.get(Backup, parent_id)
        if parent is None or any(item.id == parent.id for item in chain):
            raise HTTPException(status_code=409, detail="Цепочка резервных копий повреждена")
        chain.append(parent)
    chain.reverse()

    restored_files: dict[str, bytes] = {}
    database_snapshot: object | None = None
    expected_state: dict[str, str] = {}
    for item in chain:
        manifest = read_backup_manifest(item)
        archive_path = safe_backup_path(item)
        if item.backup_type == "full":
            restored_files.clear()
            expected_state.clear()
        try:
            with zipfile.ZipFile(archive_path) as archive:
                database_bytes = archive.read("database.json")
                if sha256(database_bytes).hexdigest() != manifest.get("database_sha256"):
                    raise ValueError("database snapshot checksum mismatch")
                if item.id == backup.id:
                    database_snapshot = json.loads(database_bytes.decode("utf-8"))
                deleted_names = manifest.get("deleted_files")
                if not isinstance(deleted_names, list):
                    raise ValueError("deleted files manifest missing")
                for deleted_name in deleted_names:
                    restored_files.pop(validate_archive_entry_name(deleted_name), None)
                    expected_state.pop(deleted_name, None)
                file_entries = manifest.get("files")
                if not isinstance(file_entries, list):
                    raise ValueError("files manifest missing")
                for entry in file_entries:
                    if not isinstance(entry, dict):
                        raise ValueError("invalid file entry")
                    name = validate_archive_entry_name(entry.get("name"))
                    content = archive.read(name)
                    digest = sha256(content).hexdigest()
                    if digest != entry.get("sha256"):
                        raise ValueError(f"file checksum mismatch: {name}")
                    restored_files[name] = content
                    expected_state[name] = digest
                state = manifest.get("files_state")
                if not isinstance(state, dict):
                    raise ValueError("file state missing")
                if expected_state != state:
                    raise ValueError("incremental file state is inconsistent")
        except (zipfile.BadZipFile, KeyError, ValueError, json.JSONDecodeError) as error:
            raise HTTPException(status_code=422, detail=f"Проверка копии не пройдена: {error}") from None
    if (
        not isinstance(database_snapshot, dict)
        or not isinstance(database_snapshot.get("data_sets"), list)
    ):
        raise HTTPException(status_code=422, detail="Снимок базы данных отсутствует")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(BACKUP_DIR)) as temp_dir:
        temp_root = Path(temp_dir)
        staged_files = temp_root / "staged"
        previous_files = temp_root / "previous"
        staged_files.mkdir()
        previous_files.mkdir()
        for path in UPLOAD_DIR.iterdir():
            if path.is_file():
                shutil.copy2(path, previous_files / path.name)
        for name, content in restored_files.items():
            (staged_files / name).write_bytes(content)
        files_replaced = False
        try:
            await restore_database_snapshot(db, database_snapshot)
            backup.status = "restored"
            backup.restored_at = datetime.now(timezone.utc)
            backup.verification_details = (
                f"Restored database metadata and verified {len(restored_files)} file(s)"
            )
            await log_audit_event(
                db, user, "backup_restored",
                details=f"backup_id={backup_id}; restored_files={len(restored_files)}",
            )
            files_replaced = True
            for path in UPLOAD_DIR.iterdir():
                if path.is_file():
                    path.unlink()
            for path in staged_files.iterdir():
                shutil.copy2(path, UPLOAD_DIR / path.name)
            await db.commit()
        except Exception:
            await db.rollback()
            if files_replaced:
                for path in UPLOAD_DIR.iterdir():
                    if path.is_file():
                        path.unlink()
                for path in previous_files.iterdir():
                    shutil.copy2(path, UPLOAD_DIR / path.name)
            raise
    return {
        "status": "restored",
        "verified_files": str(len(restored_files)),
        "restored_data_sets": str(len(database_snapshot["data_sets"])),
    }
