from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, require_roles
from app.db.session import get_db
from app.models.data import AccessRequest, DataSet, RequestStatus
from app.models.user import User, UserRole
from app.schemas.data import AccessRequestCreate, AccessRequestResponse, DataSetResponse
from app.services.audit import log_audit_event

router = APIRouter(prefix="/data", tags=["Данные и заявки"])
Db = Annotated[AsyncSession, Depends(get_db)]
UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
ALLOWED_TYPES = {"csv", "json", "excel", "word", "text", "other"}
TYPE_EXTENSIONS = {
    "csv": {".csv"},
    "json": {".json"},
    "excel": {".xls", ".xlsx"},
    "word": {".doc", ".docx"},
    "text": {".txt"},
}


async def store_upload(upload: UploadFile, data_type: str) -> tuple[str, str]:
    if not upload.filename:
        raise HTTPException(status_code=422, detail="Файл не выбран")
    suffix = Path(upload.filename).suffix.lower()
    allowed_extensions = TYPE_EXTENSIONS.get(data_type)
    if allowed_extensions and suffix not in allowed_extensions:
        raise HTTPException(
            status_code=422,
            detail=f"Для типа {data_type} допустимы файлы: {', '.join(sorted(allowed_extensions))}",
        )
    safe_name = f"{uuid4().hex}{suffix}"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target = UPLOAD_DIR / safe_name
    with target.open("wb") as saved_file:
        while chunk := await upload.read(1024 * 1024):
            saved_file.write(chunk)
    return upload.filename[:255], str(target.relative_to(UPLOAD_DIR.parent))


async def get_data_set(data_id: int, db: AsyncSession) -> DataSet:
    data_set = await db.get(DataSet, data_id)
    if data_set is None:
        raise HTTPException(status_code=404, detail="Набор данных не найден")
    return data_set


async def has_access(data_set: DataSet, user: User, db: AsyncSession) -> bool:
    if user.role in (UserRole.ADMIN, UserRole.DATA_OWNER) or data_set.owner_id == user.id:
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
    if expired is not None:
        await log_audit_event(
            db, user, "access_expired", data_id=data_set.id,
            data_name=data_set.name,
            details=f"Access expired at {expired.access_until.isoformat()}",
        )
        await db.commit()
    return False


@router.get("", response_model=list[DataSetResponse])
async def list_data(db: Db, user: Annotated[User, Depends(get_current_user)]) -> list[DataSetResponse]:
    data_sets = (await db.scalars(select(DataSet).order_by(DataSet.created_at.desc()))).all()
    return [
        DataSetResponse.model_validate(data_set).model_copy(
            update={"has_access": await has_access(data_set, user, db)}
        )
        for data_set in data_sets
    ]


@router.post("", response_model=DataSetResponse, status_code=status.HTTP_201_CREATED)
async def create_data(
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
    name: Annotated[str, Form(min_length=1, max_length=255)],
    data_type: Annotated[str, Form()],
    description: Annotated[str, Form()] = "",
    content: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
) -> DataSet:
    if data_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=422, detail="Недопустимый тип данных")
    file_name = file_path = None
    if file is not None:
        file_name, file_path = await store_upload(file, data_type)
    data_set = DataSet(
        name=name,
        data_type=data_type,
        description=description,
        content=content,
        file_name=file_name,
        file_path=file_path,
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
    await log_audit_event(db, user, "data_downloaded", data_id=data_set.id, data_name=data_set.name)
    await db.commit()
    if data_set.file_path:
        file_path = Path(__file__).resolve().parents[2] / data_set.file_path
        if file_path.is_file():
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
    if file is not None:
        data_set.file_name, data_set.file_path = await store_upload(file, data_type)
    await db.commit()
    await db.refresh(data_set)
    await log_audit_event(db, user, "data_updated", data_id=data_set.id, data_name=data_set.name)
    await db.commit()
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
    await db.execute(delete(AccessRequest).where(AccessRequest.data_id == data_id))
    await db.delete(data_set)
    await db.commit()
    await log_audit_event(db, user, "data_deleted", data_id=data_id, data_name=data_set.name)
    await db.commit()


@router.post("/{data_id}/requests", response_model=AccessRequestResponse, status_code=201)
async def request_access(
    data_id: int,
    payload: AccessRequestCreate,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> AccessRequest:
    await get_data_set(data_id, db)
    access_until = payload.access_until
    if access_until.tzinfo is None:
        access_until = access_until.replace(tzinfo=timezone.utc)
    if access_until <= datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="Срок доступа должен быть в будущем")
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
        data_id=data_id, user_id=user.id, reason=payload.reason, access_until=access_until
    )
    db.add(access_request)
    await db.commit()
    await db.refresh(access_request)
    await log_audit_event(db, user, "access_requested", data_id=data_id, data_name=(await get_data_set(data_id, db)).name)
    await db.commit()
    return access_request


@router.get("/requests/mine", response_model=list[AccessRequestResponse])
async def my_requests(
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> list[AccessRequestResponse]:
    rows = (
        await db.execute(
            select(AccessRequest, DataSet.name, DataSet.data_type)
            .join(DataSet, DataSet.id == AccessRequest.data_id)
            .where(AccessRequest.user_id == user.id)
            .order_by(AccessRequest.created_at.desc())
        )
    ).all()
    return [
        AccessRequestResponse.model_validate(request).model_copy(
            update={"data_name": name, "data_type": data_type}
        )
        for request, name, data_type in rows
    ]


@router.get("/requests/owner", response_model=list[AccessRequestResponse])
async def owner_requests(
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> list[AccessRequestResponse]:
    query = (
        select(AccessRequest, DataSet.name, DataSet.data_type, User.email)
        .select_from(AccessRequest)
        .join(DataSet, DataSet.id == AccessRequest.data_id)
        .join(User, User.id == AccessRequest.user_id)
    )
    if user.role != UserRole.ADMIN:
        query = query.where(DataSet.owner_id == user.id)
    rows = (await db.execute(query.order_by(AccessRequest.created_at.desc()))).all()
    return [
        AccessRequestResponse.model_validate(request).model_copy(
            update={"data_name": name, "data_type": data_type, "user_email": email}
        )
        for request, name, data_type, email in rows
    ]


@router.post("/requests/{request_id}/approve", response_model=AccessRequestResponse)
async def approve_request(
    request_id: int,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> AccessRequest:
    access_request = await db.get(AccessRequest, request_id)
    if access_request is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    data_set = await get_data_set(access_request.data_id, db)
    if user.role != UserRole.ADMIN and data_set.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Заявка относится не к вашим данным")
    access_request.status = RequestStatus.APPROVED
    access_request.rejection_reason = None
    await db.commit()
    await db.refresh(access_request)
    await log_audit_event(db, user, "access_granted", data_id=data_set.id, data_name=data_set.name)
    await db.commit()
    return access_request


@router.post("/requests/{request_id}/reject", response_model=AccessRequestResponse)
async def reject_request(
    request_id: int,
    rejection_reason: str,
    db: Db,
    user: Annotated[User, Depends(require_roles(UserRole.ADMIN, UserRole.DATA_OWNER))],
) -> AccessRequest:
    access_request = await db.get(AccessRequest, request_id)
    if access_request is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    data_set = await get_data_set(access_request.data_id, db)
    if user.role != UserRole.ADMIN and data_set.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Заявка относится не к вашим данным")
    access_request.status = RequestStatus.REJECTED
    access_request.rejection_reason = rejection_reason
    await db.commit()
    await db.refresh(access_request)
    await log_audit_event(db, user, "access_rejected", data_id=data_set.id, data_name=data_set.name, details=rejection_reason)
    await db.commit()
    return access_request
