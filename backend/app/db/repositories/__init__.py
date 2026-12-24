"""Basic repositories for the backend core."""

from app.db.repositories.devices import DeviceRepository
from app.db.repositories.entries import EntryRepository
from app.db.repositories.habits import HabitRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.users import UserRepository

__all__ = [
    "DeviceRepository",
    "EntryRepository",
    "HabitRepository",
    "TaskRepository",
    "UserRepository",
]
