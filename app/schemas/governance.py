from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RetentionUpdate(BaseModel):
    retention_days: int = Field(ge=1, le=36500)

    archive_after_days: int = Field(
        ge=1,
        le=36500
    )

    classification: Literal[
        "public",
        "internal",
        "confidential"
    ]


class QualityCheck(BaseModel):
    duplicate_confirmed: bool = False
    result: str = Field(min_length=1, max_length=500)


class AuditEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    actor_email: str
    data_id: int | None
    data_name: str | None
    details: str
    created_at: datetime


class BackupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    backup_type: str
    file_name: str
    checksum: str
    size_bytes: int
    parent_backup_id: int | None = None
    status: str
    verification_details: str
    created_at: datetime
    verified_at: datetime | None
    restored_at: datetime | None


class StorageParametersUpdate(BaseModel):
    cost_rub_per_gib_month: float = Field(ge=0, le=1_000_000)
    energy_kwh_per_tib_month: float = Field(ge=0, le=1_000_000)
    source: str = Field(min_length=3, max_length=1000)
