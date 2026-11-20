from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RetentionUpdate(BaseModel):
    retention_days: int = Field(ge=1, le=36500)
    archive_after_days: int = Field(ge=1, le=36500)
    classification: str = Field(min_length=1, max_length=50)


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
    status: str
    verification_details: str
    created_at: datetime
    verified_at: datetime | None
    restored_at: datetime | None
