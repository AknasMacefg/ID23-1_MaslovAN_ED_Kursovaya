from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from app.models.data import AccessRequest, RequestStatus


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def calculate_access_metrics(
    requests: Iterable[AccessRequest],
    days: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    request_rows = list(requests)
    current_time = _as_utc(now or datetime.now(timezone.utc))
    cutoff_date = (current_time - timedelta(days=days - 1)).date()
    decision_by_day: dict[str, list[float]] = defaultdict(list)
    first_access_by_day: dict[str, list[float]] = defaultdict(list)
    decision_seconds: list[float] = []
    first_access_seconds: list[float] = []

    for request in request_rows:
        created_at = _as_utc(request.created_at)
        if request.responded_at:
            responded_at = _as_utc(request.responded_at)
            decision_day = responded_at.date()
            if (
                responded_at >= created_at
                and cutoff_date <= decision_day <= current_time.date()
            ):
                duration = (responded_at - created_at).total_seconds()
                decision_seconds.append(duration)
                decision_by_day[decision_day.isoformat()].append(duration)
        if (
            request.status == RequestStatus.APPROVED
            and request.responded_at
            and request.first_accessed_at
        ):
            approved_at = _as_utc(request.responded_at)
            first_accessed_at = _as_utc(request.first_accessed_at)
            access_day = first_accessed_at.date()
            if (
                first_accessed_at >= approved_at
                and cutoff_date <= access_day <= current_time.date()
            ):
                duration = (first_accessed_at - approved_at).total_seconds()
                first_access_seconds.append(duration)
                first_access_by_day[access_day.isoformat()].append(duration)

    series = []
    for offset in range(days):
        day = cutoff_date + timedelta(days=offset)
        key = day.isoformat()
        decisions = decision_by_day.get(key, [])
        first_accesses = first_access_by_day.get(key, [])
        series.append(
            {
                "date": key,
                "decisions": len(decisions),
                "average_decision_seconds": round(sum(decisions) / len(decisions), 2) if decisions else None,
                "first_accesses": len(first_accesses),
                "average_first_access_seconds": round(sum(first_accesses) / len(first_accesses), 2) if first_accesses else None,
            }
        )

    return {
        "access_requests_count": len(request_rows),
        "resolved_requests_count": len(decision_seconds),
        "average_decision_seconds": round(sum(decision_seconds) / len(decision_seconds), 2) if decision_seconds else None,
        "maximum_decision_seconds": round(max(decision_seconds), 2) if decision_seconds else None,
        "first_access_count": len(first_access_seconds),
        "average_first_access_seconds": round(sum(first_access_seconds) / len(first_access_seconds), 2) if first_access_seconds else None,
        "maximum_first_access_seconds": round(max(first_access_seconds), 2) if first_access_seconds else None,
        "series": series,
    }
