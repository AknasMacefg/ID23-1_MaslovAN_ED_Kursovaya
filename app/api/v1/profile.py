from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, require_roles
from app.core.security import hash_password
from app.db.session import get_db
from app.models.data import AccessRequest, DataSet
from app.models.governance import AuditEvent, Backup, StorageParameters
from app.models.user import User, UserRole
from app.schemas.auth import UserResponse
from app.schemas.data import UserRoleUpdate
from app.schemas.profile import AdminUserCreate, ProfileUpdate
from app.services.audit import log_audit_event

router = APIRouter(tags=["Профиль и пользователи"])
Db = Annotated[AsyncSession, Depends(get_db)]


@router.patch("/profile", response_model=UserResponse)
async def update_profile(
    payload: ProfileUpdate,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if payload.email is not None:
        email = str(payload.email).lower()
        duplicate = await db.scalar(
            select(User).where(User.email == email, User.id != user.id)
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="Такой email уже занят")
        user.email = email
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Не удалось обновить профиль") from None
    await db.refresh(user)
    return user


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    db: Db,
    _: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> list[User]:
    return list((await db.scalars(select(User).order_by(User.created_at.desc()))).all())


@router.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: AdminUserCreate,
    db: Db,
    admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> User:
    email = str(payload.email).lower()
    existing_user = await db.scalar(select(User).where(User.email == email))
    if existing_user is not None:
        raise HTTPException(status_code=409, detail="Пользователь с таким email уже существует")
    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        role=payload.role,
    )
    db.add(user)
    try:
        await db.flush()
        await log_audit_event(
            db,
            admin,
            "user_created",
            details=f"user_id={user.id}; email={user.email}; role={user.role.value}",
        )
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Пользователь с таким email уже существует",
        ) from None
    await db.refresh(user)
    return user


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    db: Db,
    admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> Response:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="Нельзя удалить текущую учётную запись")

    owned_data_count = await db.scalar(
        select(func.count(DataSet.id)).where(DataSet.owner_id == user.id)
    ) or 0
    created_backup_count = await db.scalar(
        select(func.count(Backup.id)).where(Backup.created_by == user.id)
    ) or 0
    if owned_data_count or created_backup_count:
        dependencies = []
        if owned_data_count:
            dependencies.append(f"наборов данных: {owned_data_count}")
        if created_backup_count:
            dependencies.append(f"резервных копий: {created_backup_count}")
        raise HTTPException(
            status_code=409,
            detail=(
                "Нельзя удалить пользователя, пока за ним числятся "
                + " и ".join(dependencies)
                + ". Передайте данные другому владельцу или удалите их."
            ),
        )

    if user.role == UserRole.ADMIN:
        admin_count = await db.scalar(
            select(func.count(User.id)).where(User.role == UserRole.ADMIN)
        ) or 0
        if admin_count <= 1:
            raise HTTPException(
                status_code=409,
                detail="Нельзя удалить последнюю учётную запись администратора",
            )

    await db.execute(delete(AccessRequest).where(AccessRequest.user_id == user.id))
    await db.execute(
        update(AccessRequest)
        .where(AccessRequest.responded_by_id == user.id)
        .values(responded_by_id=None)
    )
    await db.execute(
        update(AuditEvent).where(AuditEvent.actor_id == user.id).values(actor_id=None)
    )
    await db.execute(
        update(StorageParameters)
        .where(StorageParameters.updated_by == user.id)
        .values(updated_by=None)
    )
    await db.execute(
        update(DataSet)
        .where(DataSet.deletion_confirmed_by == user.id)
        .values(deletion_confirmed_by=None)
    )
    await log_audit_event(
        db,
        admin,
        "user_deleted",
        details=f"user_id={user.id}; email={user.email}; removed_requests=owned",
    )
    await db.delete(user)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/users/{user_id}/role", response_model=UserResponse)
async def update_user_role(
    user_id: int,
    payload: UserRoleUpdate,
    db: Db,
    admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user.id == admin.id and payload.role != UserRole.ADMIN:
        raise HTTPException(status_code=400, detail="Нельзя снять роль у текущего администратора")
    user.role = payload.role
    await db.commit()
    await db.refresh(user)
    return user


@router.patch("/users/{user_id}/status", response_model=UserResponse)
async def update_user_status(
    user_id: int,
    is_active: bool,
    db: Db,
    admin: Annotated[User, Depends(require_roles(UserRole.ADMIN))],
) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user.id == admin.id and not is_active:
        raise HTTPException(status_code=400, detail="Нельзя заблокировать текущего администратора")
    user.is_active = is_active
    await db.commit()
    await db.refresh(user)
    return user
