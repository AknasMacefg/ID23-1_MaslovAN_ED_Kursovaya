from datetime import datetime, timedelta
from math import ceil


def access_expiration_after_approval(
    requested_duration_minutes: int | None,
    created_at: datetime,
    legacy_access_until: datetime | None,
    approved_at: datetime,
) -> datetime:
    if requested_duration_minutes is None:
        if legacy_access_until is None:
            raise ValueError("Access request duration is missing")
        requested_duration_minutes = max(
            1,
            ceil((legacy_access_until - created_at).total_seconds() / 60),
        )
    if requested_duration_minutes < 1:
        raise ValueError("Access request duration must be positive")
    return approved_at + timedelta(minutes=requested_duration_minutes)
