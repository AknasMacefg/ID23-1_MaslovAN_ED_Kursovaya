from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuditAction(StrEnum):
    DATA_CREATED = "data_created"
    DATA_UPDATED = "data_updated"
    DATA_VIEWED = "data_viewed"
    DATA_DOWNLOADED = "data_downloaded"
    ACCESS_REQUESTED = "access_requested"
    ACCESS_GRANTED = "access_granted"
    ACCESS_REJECTED = "access_rejected"
    ACCESS_EXPIRED = "access_expired"
    DATA_ARCHIVED = "data_archived"
    DATA_DELETED = "data_deleted"
    BACKUP_CREATED = "backup_created"
    BACKUP_VERIFIED = "backup_verified"
    BACKUP_RESTORED = "backup_restored"
    QUALITY_CHECKED = "quality_checked"
    DUPLICATE_CONFIRMED = "duplicate_confirmed"
    USER_CREATED = "user_created"
    USER_DELETED = "user_deleted"


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_email: Mapped[str] = mapped_column(String(320), nullable=False)
    data_id: Mapped[int | None] = mapped_column(ForeignKey("data_sets.id"), nullable=True)
    data_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Backup(Base):
    __tablename__ = "backups"

    id: Mapped[int] = mapped_column(primary_key=True)
    backup_type: Mapped[str] = mapped_column(String(20), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    parent_backup_id: Mapped[int | None] = mapped_column(ForeignKey("backups.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="created", nullable=False)
    verification_details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StorageParameters(Base):
    __tablename__ = "storage_parameters"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    cost_rub_per_gib_month: Mapped[float | None] = mapped_column(Float, nullable=True)
    energy_kwh_per_tib_month: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
