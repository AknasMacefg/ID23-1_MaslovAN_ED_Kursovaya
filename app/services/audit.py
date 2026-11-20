from sqlalchemy.ext.asyncio import AsyncSession

from app.models.governance import AuditEvent
from app.models.user import User


async def log_audit_event(
    db: AsyncSession,
    actor: User,
    action: str,
    *,
    data_id: int | None = None,
    data_name: str | None = None,
    details: str = "",
) -> None:
    db.add(
        AuditEvent(
            action=action,
            actor_id=actor.id,
            actor_email=actor.email,
            data_id=data_id,
            data_name=data_name,
            details=details,
        )
    )
