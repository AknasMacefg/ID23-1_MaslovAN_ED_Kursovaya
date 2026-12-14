from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.data import DataSet, DataType, RequestStatus
from app.models.user import UserRole


class DataSetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    data_type: DataType = DataType.OTHER
    description: str = Field(default="", max_length=5000)
    content: str = Field(default="", max_length=1_000_000)


class DataSetResponse(DataSetCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_id: int
    created_at: datetime
    file_name: str | None = None
    size_bytes: int = 0
    checksum_sha256: str | None = None
    source_created_at: datetime | None = None
    modified_at: datetime | None = None
    last_accessed_at: datetime | None = None
    retention_days: int | None = None
    archive_after_days: int | None = None
    classification: str = "internal"
    is_archived: bool = False
    has_access: bool = False


class DataSetListResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    data_type: DataType
    description: str | None = None
    owner_id: int
    owner_display_name: str | None = None
    created_at: datetime
    file_name: str | None = None
    size_bytes: int = 0
    checksum_sha256: str | None = None
    source_created_at: datetime | None = None
    modified_at: datetime | None = None
    last_accessed_at: datetime | None = None
    retention_days: int | None = None
    archive_after_days: int | None = None
    classification: str = "internal"
    is_archived: bool = False
    has_access: bool = False

    @classmethod
    def from_data_set(
        cls,
        data_set: DataSet,
        has_access: bool,
        owner_display_name: str | None = None,
    ) -> "DataSetListResponse":
        response = cls.model_validate(data_set)
        return response.model_copy(
            update={
                "description": data_set.description if has_access else None,
                "has_access": has_access,
                "owner_display_name": owner_display_name,
            }
        )


class AccessRequestCreate(BaseModel):
    reason: str = Field(min_length=1, max_length=5000)
    requested_duration_minutes: int = Field(ge=1, le=1440)


class AccessRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    data_id: int
    user_id: int
    reason: str
    access_until: datetime | None
    requested_duration_minutes: int | None = None
    status: RequestStatus
    rejection_reason: str | None
    responded_by_id: int | None = None
    created_at: datetime
    responded_at: datetime | None = None
    first_accessed_at: datetime | None = None
    responded_by_email: str | None = None
    data_name: str | None = None
    data_type: DataType | None = None
    user_email: str | None = None
    user_role: UserRole | None = None
    data_owner_email: str | None = None


class UserRoleUpdate(BaseModel):
    role: UserRole
