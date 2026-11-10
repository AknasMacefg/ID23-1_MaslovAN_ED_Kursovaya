from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, require_roles
from app.core.security import hash_password
from app.db.session import get_db
from app.models.user import User, UserRole
from app.schemas.auth import UserResponse
from app.schemas.data import UserRoleUpdate
from app.schemas.profile import ProfileUpdate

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
