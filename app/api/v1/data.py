from datetime import datetime, timezone
from pathlib import Path
import shutil
from typing import Annotated, TypeAlias
from uuid import uuid4

from app import db
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import delete, select, update
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, require_roles
from app.core.config import get_settings
from app.db.session import get_db
from app.models import user
from app.models.data import AccessRequest, DataSet, RequestStatus
from app.models.governance import AuditEvent
from app.models.user import User, UserRole
from app.schemas.data import (
    AccessRequestCreate,
    AccessRequestResponse,
    DataSetListResponse,
    DataSetResponse,
)
from app.services.access_control import can_access_without_request
from app.services.access_requests import access_expiration_after_approval
from app.services.audit import log_audit_event
from app.services.file_uploads import (
    MAX_UPLOAD_BYTES,
    UploadTooLargeError,
    InvalidUploadContentError,
    validate_upload_content,
    resolve_upload_path,
    write_upload_with_limit,
)
from app.services.inventory import (
    InventoryMetadata,
    metadata_for_bytes,
    metadata_for_file,
    redundancy_report,
)

router = APIRouter(prefix="/data", tags=["Данные и заявки"])
Db: TypeAlias = Annotated[AsyncSession, Depends(get_db)]
UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
ALLOWED_TYPES = {"csv", "json", "excel", "word", "text", "other"}
TYPE_EXTENSIONS = {
    "csv": {".csv"},
    "json": {".json"},
    "excel": {".xls", ".xlsx"},
    "word": {".doc", ".docx"},
    "text": {".txt"},

    # Для типа "other" разрешаем только поддерживаемые форматы.
    "other": {
        ".csv",
        ".json",
        ".xls",
        ".xlsx",
        ".doc",
        ".docx",
        ".txt",
    },
}
EXTENSION_TYPES = {
    ".csv": "csv",
    ".json": "json",
    ".xls": "excel",
    ".xlsx": "excel",
    ".doc": "word",
    ".docx": "word",
    ".txt": "text",
}


async def store_upload(
    upload: UploadFile,
    data_type: str,
    source_modified_at: datetime | None = None,
) -> tuple[str, str, InventoryMetadata]:

    if not upload.filename:
        raise HTTPException(
            status_code=422,
            detail="Файл не выбран",
        )

    # Удаляем части пути, переданные клиентом.
    normalized_name = upload.filename.replace("\\", "/")
    display_name = normalized_name.rsplit("/", 1)[-1]

    # Убираем управляющие символы.
    display_name = "".join(
        char for char in display_name
        if char.isprintable()
    ).strip()

    if not display_name or display_name in {".", ".."}:
        raise HTTPException(
            status_code=422,
            detail="Некорректное имя файла",
        )

    suffix = Path(display_name).suffix.lower()

    allowed_extensions = TYPE_EXTENSIONS.get(data_type)

    if not allowed_extensions or suffix not in allowed_extensions:
        raise HTTPException(
            status_code=422,
            detail="Недопустимое расширение файла",
        )

    # Имя файла генерирует сервер.
    safe_name = f"{uuid4().hex}{suffix}"

    UPLOAD_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    target = UPLOAD_DIR / safe_name

    completed = False

    try:

        # Проверяем размер.
        await write_upload_with_limit(
            upload,
            target,
        )

        # Проверяем фактическое содержимое.
        validate_upload_content(
            target,
            suffix,
        )

        # Считаем контрольную сумму и размер.
        metadata = metadata_for_file(target)

        if source_modified_at is not None:
            metadata["modified_at"] = source_modified_at

        completed = True

        return (
            display_name[:255],
            str(target.relative_to(UPLOAD_DIR.parent)),
            metadata,
        )

    except UploadTooLargeError as error:

        raise HTTPException(
            status_code=413,
            detail="Размер файла превышает 1 ГБ",
        ) from error

    except InvalidUploadContentError as error:

        raise HTTPException(
            status_code=422,
            detail=str(error),
        ) from error

    finally:

        # Удаляем временный файл при любой ошибке.
        if not completed and target.exists():
            target.unlink()


def resolve_stored_file_path(
    file_path: str | None,
) -> Path | None:

    if not file_path:
        return None

    try:
        return resolve_upload_path(
            file_path,
            UPLOAD_DIR,
        )

    except ValueError as error:

        raise HTTPException(
            status_code=500,
            detail="Некорректный путь к файлу в хранилище",
        ) from error

async def get_data_set(data_id: int, db: AsyncSession) -> DataSet:
    data_set = await db.get(DataSet, data_id)
    if data_set is None:
        raise HTTPException(status_code=404, detail="Набор данных не найден")
    return data_set


async def has_access(data_set: DataSet, user: User, db: AsyncSession) -> bool:
    if can_access_without_request(data_set, user):
        return True
    request = await db.scalar(
        select(AccessRequest).where(
            AccessRequest.data_id == data_set.id,
            AccessRequest.user_id == user.id,
            AccessRequest.status == RequestStatus.APPROVED,
            AccessRequest.access_until > datetime.now(timezone.utc),
        )
    )
    if request is not None:
        return True
    expired = await db.scalar(
        select(AccessRequest).where(
            AccessRequest.data_id == data_set.id,
            AccessRequest.user_id == user.id,
            AccessRequest.status == RequestStatus.APPROVED,
            AccessRequest.access_until <= datetime.now(timezone.utc),
        )
    )
    #if expired is not None:
    #    await log_audit_event(
    #        db, user, "access_expired", data_id=data_set.id,
    #        data_name=data_set.name,
    #        details=f"Access expired at {expired.access_until.isoformat()}",
    #    )
    #    await db.commit()
    return False


async def record_data_access(data_set: DataSet, user: User, db: AsyncSession) -> None:
    now = datetime.now(timezone.utc)
    data_set.last_accessed_at = now
    requests = await db.scalars(
        select(AccessRequest).where(
            AccessRequest.data_id == data_set.id,
            AccessRequest.user_id == user.id,
            AccessRequest.status == RequestStatus.APPROVED,
            AccessRequest.access_until > now,
            AccessRequest.first_accessed_at.is_(None),
        )
    )
    for access_request in requests:
        access_request.first_accessed_at = now


@router.get("", response_model=list[DataSetListResponse])
async def list_data(
    db: Db,
    user: Annotated[User, Depends(get_current_user)]
) -> list[DataSetListResponse]:

    rows = (
        await db.execute(
            select(DataSet, User.email)
            .join(User, User.id == DataSet.owner_id)
            .order_by(DataSet.created_at.desc())
        )
    ).all()

    responses: list[DataSetListResponse] = []

    # Роли, которым необходимы технические метаданные
    # всех наборов для выполнения служебных задач.
    metadata_roles = {
        UserRole.ADMIN,
        UserRole.DATA_STEWARD,
        UserRole.STORAGE_ADMIN,
    }

    for data_set, owner_email in rows:

        # Проверяем право доступа к содержимому.
        user_has_access = await has_access(data_set, user, db)

        # Проверяем, является ли пользователь владельцем.
        is_owner = data_set.owner_id == user.id

        # Проверяем право просмотра метаданных.
        can_see_metadata = (
            is_owner
            or user_has_access
            or user.role in metadata_roles
        )

        responses.append(
            DataSetListResponse.from_data_set(
                data_set=data_set,
                has_access=user_has_access,
                can_see_metadata=can_see_metadata,
                is_owner=is_owner,
                owner_display_name=(
                    owner_email.partition("@")[0]
                    if can_see_metadata
                    else None
                ),
            )
        )

    return responses


@router.get("/analysis/redundancy")
async def analyze_redundancy(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_STEWARD))],
    inactive_days: int = 90,
) -> dict[str, object]:
    if not 1 <= inactive_days <= 36500:
        raise HTTPException(status_code=422, detail="Период неактивности должен быть от 1 до 36500 дней")
    data_sets = list((await db.scalars(select(DataSet).order_by(DataSet.id))).all())
    return redundancy_report(data_sets, inactive_days)


@router.post("/inventory/scan")
async def scan_inventory_source(
    db: Db,
    user: Annotated[
        User,
        Depends(require_roles(UserRole.ADMIN, UserRole.DATA_STEWARD)),
    ],
) -> dict[str, int | str]:
    source_root = get_settings().inventory_source_dir.expanduser().resolve()
    if not source_root.is_dir():
        raise HTTPException(
            status_code=503,
            detail=f"Каталог источника данных недоступен: {source_root}",
        )
    existing_rows = list((await db.scalars(select(DataSet))).all())
    existing_by_path = {
        data_set.source_path: data_set
        for data_set in existing_rows
        if data_set.source_path is not None
    }
    new_paths: list[Path] = []
    replaced_paths: list[str] = []
    added = updated = unchanged = scanned = 0
    try:
        for source_file in sorted(source_root.rglob("*")):
            if source_file.name == ".gitkeep" or source_file.is_symlink() or not source_file.is_file():
                continue
            resolved_source = source_file.resolve()
            if not resolved_source.is_relative_to(source_root):
                continue
            relative_path = source_file.relative_to(source_root).as_posix()
            if len(relative_path) > 1000:
                raise HTTPException(status_code=422, detail="Путь объекта источника слишком длинный")
            scanned += 1
            data_type = EXTENSION_TYPES.get(source_file.suffix.lower(), "other")
            metadata = metadata_for_file(resolved_source)
            data_set = existing_by_path.get(relative_path)
            if (
                data_set is not None
                and data_set.checksum_sha256 == metadata["checksum_sha256"]
                and data_set.size_bytes == metadata["size_bytes"]
                and data_set.modified_at == metadata["modified_at"]
                and data_set.file_name == source_file.name[:255]
                and data_set.data_type == data_type
            ):
                unchanged += 1
                continue

            safe_name = f"{uuid4().hex}{source_file.suffix.lower()}"
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            target = UPLOAD_DIR / safe_name
            shutil.copyfile(resolved_source, target)
            new_paths.append(target)
            stored_path = str(target.relative_to(UPLOAD_DIR.parent))
            if data_set is None:
                data_set = DataSet(
                    name=relative_path[:255],
                    data_type=data_type,
                    description="Импортировано из настроенного файлового источника",
                    file_name=source_file.name[:255],
                    file_path=stored_path,
                    source_path=relative_path,
                    owner_id=user.id,
                    **metadata,
                )
                db.add(data_set)
                await db.flush()
                await log_audit_event(
                    db,
                    user,
                    "data_created",
                    data_id=data_set.id,
                    data_name=data_set.name,
                    details=f"Filesystem inventory: {relative_path}",
                )
                existing_by_path[relative_path] = data_set
                added += 1
            else:
                if data_set.file_path:
                    replaced_paths.append(data_set.file_path)
                data_set.file_name = source_file.name[:255]
                data_set.file_path = stored_path
                data_set.data_type = data_type
                data_set.size_bytes = metadata["size_bytes"]
                data_set.checksum_sha256 = metadata["checksum_sha256"]
                data_set.source_created_at = metadata["source_created_at"]
                data_set.modified_at = metadata["modified_at"]
                await log_audit_event(
                    db,
                    user,
                    "data_updated",
                    data_id=data_set.id,
                    data_name=data_set.name,
                    details=f"Filesystem inventory updated: {relative_path}",
                )
                updated += 1
        await db.commit()
    except OSError as error:
        await db.rollback()
        for path in new_paths:
            if path.is_file():
                path.unlink()
        raise HTTPException(
            status_code=503,
            detail=f"Не удалось прочитать файловый источник: {error}",
        ) from None
    except Exception:
        await db.rollback()
        for path in new_paths:
            if path.is_file():
                path.unlink()
        raise

    for relative_path in replaced_paths:
        old_path = Path(__file__).resolve().parents[2] / relative_path
        if old_path.is_file():
            old_path.unlink()
    return {
        "source_files_seen": scanned,
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
    }


@router.post("", response_model=DataSetResponse, status_code=status.HTTP_201_CREATED)
async def create_data(
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
    name: Annotated[str, Form(min_length=1, max_length=255)],
    data_type: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    content: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
    source_modified_at: Annotated[datetime | None, Form()] = None,
) -> DataSet:
    if data_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=422, detail="Недопустимый тип данных")
    file_name = file_path = None
    metadata: InventoryMetadata = metadata_for_bytes(content.encode("utf-8"))
    if file is not None:
        file_name, file_path, metadata = await store_upload(file, data_type, source_modified_at)
    data_set = DataSet(
        name=name,
        data_type=data_type,
        description=description,
        content=content,
        file_name=file_name,
        file_path=file_path,
        **metadata,
        owner_id=user.id,
    )
    db.add(data_set)
    await db.commit()
    await db.refresh(data_set)
    await log_audit_event(db, user, "data_created", data_id=data_set.id, data_name=data_set.name)
    await db.commit()
    return data_set


@router.get("/{data_id:int}", response_model=DataSetResponse)
async def get_data(
    data_id: int,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> DataSetResponse:
    data_set = await get_data_set(data_id, db)
    if not await has_access(data_set, user, db):
        raise HTTPException(status_code=403, detail="Сначала получите доступ к данным")
    await log_audit_event(db, user, "data_viewed", data_id=data_set.id, data_name=data_set.name)
    await record_data_access(data_set, user, db)
    await db.commit()
    return DataSetResponse.model_validate(data_set).model_copy(update={"has_access": True})


@router.get("/{data_id}/download", response_class=PlainTextResponse)
async def download_data(
    data_id: int,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> PlainTextResponse:
    data_set = await get_data_set(data_id, db)
    if not await has_access(data_set, user, db):
        raise HTTPException(status_code=403, detail="Сначала получите доступ к данным")
    file_path = resolve_stored_file_path(data_set.file_path)
    if file_path and not file_path.is_file():
        raise HTTPException(status_code=404, detail="Файл набора данных отсутствует в хранилище")
    await log_audit_event(db, user, "data_downloaded", data_id=data_set.id, data_name=data_set.name)
    await record_data_access(data_set, user, db)
    await db.commit()
    if file_path:
        return FileResponse(
            file_path,
            filename=data_set.file_name or f"data-{data_id}",
            media_type="application/octet-stream",
        )
    return PlainTextResponse(
        data_set.content,
        headers={"Content-Disposition": f'attachment; filename="data-{data_id}.txt"'},
    )


@router.put("/{data_id:int}", response_model=DataSetResponse)
async def update_data(
    data_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
    name: Annotated[str, Form(min_length=1, max_length=255)],
    data_type: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    content: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
    source_modified_at: Annotated[datetime | None, Form()] = None,
) -> DataSet:
    data_set = await get_data_set(data_id, db)
    if user.role != UserRole.ADMIN and data_set.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Изменять можно только свои данные")
    if data_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=422, detail="Недопустимый тип данных")
    data_set.name = name
    data_set.data_type = data_type
    data_set.description = description
    data_set.content = content
    old_file_path_value = data_set.file_path

    old_file_path = resolve_stored_file_path(
        old_file_path_value
    )

    new_file_path_value = None
    if file is not None:
        data_set.file_name, data_set.file_path, metadata = await store_upload(
            file,
            data_type,
            source_modified_at,
        )

        new_file_path_value = data_set.file_path

        data_set.size_bytes = metadata["size_bytes"]
        data_set.checksum_sha256 = metadata["checksum_sha256"]
        data_set.source_created_at = metadata["source_created_at"]
        data_set.modified_at = metadata["modified_at"]
        data_set.size_bytes = metadata["size_bytes"]
        data_set.checksum_sha256 = metadata["checksum_sha256"]
        data_set.source_created_at = metadata["source_created_at"]
        data_set.modified_at = metadata["modified_at"]
    elif data_set.file_path is None:
        metadata = metadata_for_bytes(content.encode("utf-8"))
        data_set.size_bytes = metadata["size_bytes"]
        data_set.checksum_sha256 = metadata["checksum_sha256"]
        data_set.source_created_at = metadata["source_created_at"]
        data_set.modified_at = metadata["modified_at"]
    try:
        await db.commit()

    except Exception:

        await db.rollback()

    # Если сохранение в БД не удалось,
    # удаляем новый файл, но оставляем старый.
        if new_file_path_value:

            new_path = resolve_stored_file_path(
                new_file_path_value
        )

        if new_path:
            new_path.unlink(missing_ok=True)

        raise
    await db.refresh(data_set)
    await log_audit_event(db, user, "data_updated", data_id=data_set.id, data_name=data_set.name)
    await db.commit()
    if (
        file is not None
        and old_file_path is not None
        and old_file_path_value != data_set.file_path
    ):
        old_file_path.unlink(missing_ok=True)
    return data_set


@router.delete("/{data_id:int}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_data(
    data_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> None:
    data_set = await get_data_set(data_id, db)
    if user.role != UserRole.ADMIN and data_set.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Удалять можно только свои данные")
    file_path = resolve_stored_file_path(data_set.file_path)
    await db.execute(delete(AccessRequest).where(AccessRequest.data_id == data_id))
    await db.execute(
        update(AuditEvent).where(AuditEvent.data_id == data_id).values(data_id=None)
    )
    await log_audit_event(
        db, user, "data_deleted", data_name=data_set.name, details="Deleted by owner or administrator"
    )
    await db.delete(data_set)
    await db.commit()
    if file_path and file_path.is_file():
        file_path.unlink()


@router.post("/{data_id}/requests", response_model=AccessRequestResponse, status_code=201)
async def request_access(
    data_id: int,
    payload: AccessRequestCreate,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> AccessRequest:
    data_set = await get_data_set(data_id, db)
    existing = await db.scalar(
        select(AccessRequest).where(
            AccessRequest.data_id == data_id,
            AccessRequest.user_id == user.id,
            AccessRequest.status == RequestStatus.PENDING,
        )
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail="Заявка на эти данные уже отправлена")
    access_request = AccessRequest(
        data_id=data_id,
        user_id=user.id,
        reason=payload.reason,
        requested_duration_minutes=payload.requested_duration_minutes,
        access_until=None,
    )
    db.add(access_request)
    await db.commit()
    await db.refresh(access_request)
    await log_audit_event(db, user, "access_requested", data_id=data_id, data_name=data_set.name)
    await db.commit()
    return access_request


@router.get("/requests/mine", response_model=list[AccessRequestResponse])
async def my_requests(
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> list[AccessRequestResponse]:
    responder = aliased(User)
    rows = (
        await db.execute(
            select(AccessRequest, DataSet.name, DataSet.data_type, responder.email)
            .join(DataSet, DataSet.id == AccessRequest.data_id)
            .outerjoin(responder, responder.id == AccessRequest.responded_by_id)
            .where(AccessRequest.user_id == user.id)
            .order_by(AccessRequest.created_at.desc())
        )
    ).all()
    now = datetime.now(timezone.utc)

    return [
        AccessRequestResponse.model_validate(request).model_copy(
            update={
                "data_name": name,
                "data_type": data_type,
                "responded_by_email": responder_email,
                "display_status": (
                    "expired"
                    if (
                        request.status == RequestStatus.APPROVED
                        and request.access_until is not None
                        and request.access_until <= now
                    )
                    else request.status.value
                ),
            }
        )
        for request, name, data_type, responder_email in rows
    ]



@router.get("/requests/owner", response_model=list[AccessRequestResponse])
async def owner_requests(
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> list[AccessRequestResponse]:
    responder = aliased(User)
    data_owner = aliased(User)
    query = (
        select(
            AccessRequest,
            DataSet.name,
            DataSet.data_type,
            User.email,
            User.role,
            data_owner.email,
            responder.email,
        )
        .select_from(AccessRequest)
        .join(DataSet, DataSet.id == AccessRequest.data_id)
        .join(User, User.id == AccessRequest.user_id)
        .join(data_owner, data_owner.id == DataSet.owner_id)
        .outerjoin(responder, responder.id == AccessRequest.responded_by_id)
    )
    if user.role != UserRole.ADMIN:
        query = query.where(DataSet.owner_id == user.id)
    rows = (await db.execute(query.order_by(AccessRequest.created_at.desc()))).all()
    return [
        AccessRequestResponse.model_validate(request).model_copy(
            update={
                "data_name": name,
                "data_type": data_type,
                "user_email": email,
                "user_role": role,
                "data_owner_email": owner_email,
                "responded_by_email": responder_email,
            }
        )
        for request, name, data_type, email, role, owner_email, responder_email in rows
    ]


@router.post("/requests/{request_id}/approve", response_model=AccessRequestResponse)
async def approve_request(
    request_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> AccessRequestResponse:
    access_request = await db.get(AccessRequest, request_id)
    if access_request is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    data_set = await get_data_set(access_request.data_id, db)
    if user.role != UserRole.ADMIN and data_set.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Заявка относится не к вашим данным")
    if access_request.status != RequestStatus.PENDING:
        raise HTTPException(status_code=409, detail="Рассмотреть можно только ожидающую заявку")
    now = datetime.now(timezone.utc)
    try:
        access_request.access_until = access_expiration_after_approval(
            access_request.requested_duration_minutes,
            access_request.created_at,
            access_request.access_until,
            now,
        )
    except ValueError as error:
        raise HTTPException(status_code=409, detail="Не удалось определить срок доступа заявки") from error
    access_request.status = RequestStatus.APPROVED
    access_request.rejection_reason = None
    access_request.responded_by_id = user.id
    access_request.responded_at = now

    requester = await db.get(User, access_request.user_id)
    requester_email = requester.email if requester else f"user_id={access_request.user_id}"

    await log_audit_event(
        db,
        user,
        "access_granted",
        data_id=data_set.id,
        data_name=data_set.name,
        details=f"Одобрен доступ пользователю {requester_email}",
    )

    await db.commit()
    await db.refresh(access_request)
    return AccessRequestResponse.model_validate(access_request).model_copy(
        update={"responded_by_email": user.email}
    )


@router.post("/requests/{request_id}/reject", response_model=AccessRequestResponse)
async def reject_request(
    request_id: int,
    rejection_reason: str,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> AccessRequestResponse:
    access_request = await db.get(AccessRequest, request_id)
    if access_request is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    data_set = await get_data_set(access_request.data_id, db)
    if user.role != UserRole.ADMIN and data_set.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Заявка относится не к вашим данным")
    if access_request.status != RequestStatus.PENDING:
        raise HTTPException(status_code=409, detail="Отклонить можно только ожидающую заявку")
    access_request.status = RequestStatus.REJECTED
    access_request.rejection_reason = rejection_reason
    access_request.responded_by_id = user.id
    access_request.responded_at = datetime.now(timezone.utc)

    requester = await db.get(User, access_request.user_id)
    requester_email = requester.email if requester else f"user_id={access_request.user_id}"

    await log_audit_event(
        db,
        user,
        "access_rejected",
        data_id=data_set.id,
        data_name=data_set.name,
        details=(
            f"Отказано пользователю {requester_email}. "
            f"Причина: {rejection_reason}"
        ),
    )

    await db.commit()
    await db.refresh(access_request)
    return AccessRequestResponse.model_validate(access_request).model_copy(
        update={"responded_by_email": user.email}
    )
