"""Basic repositories for the backend core."""

from app.db.repositories.captures import CaptureRepository
from app.db.repositories.devices import DeviceRepository
from app.db.repositories.entries import EntryRepository
from app.db.repositories.habits import HabitRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.users import UserRepository
from app.db.repositories.workouts import ExerciseRepository, WorkoutRepository

__all__ = [
    "CaptureRepository",
    "DeviceRepository",
    "EntryRepository",
    "ExerciseRepository",
    "HabitRepository",
    "TaskRepository",
    "UserRepository",
    "WorkoutRepository",
]
