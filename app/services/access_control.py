from app.models.data import DataSet
from app.models.user import User, UserRole


def can_access_without_request(data_set: DataSet, user: User) -> bool:
    return user.role == UserRole.ADMIN or data_set.owner_id == user.id
