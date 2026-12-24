"""Exercise and workout session repositories, scoped to one user."""

from datetime import date, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Exercise, WorkoutSession


class ExerciseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        user_id: int,
        name: str,
        weight_mode: str,
        muscle_group: str,
        movement_pattern: str,
    ) -> Exercise:
        exercise = Exercise(
            user_id=user_id,
            name=name,
            weight_mode=weight_mode,
            muscle_group=muscle_group,
            movement_pattern=movement_pattern,
        )
        self.session.add(exercise)
        await self.session.flush()
        return exercise

    async def get(self, exercise_id: int, user_id: int) -> Exercise | None:
        return await self.session.scalar(
            select(Exercise).where(Exercise.id == exercise_id, Exercise.user_id == user_id)
        )

    async def get_by_name(self, user_id: int, name: str) -> Exercise | None:
        return await self.session.scalar(
            select(Exercise).where(Exercise.user_id == user_id, Exercise.name == name)
        )

    async def list_for_user(self, user_id: int) -> list[Exercise]:
        result = await self.session.scalars(
            select(Exercise)
            .where(Exercise.user_id == user_id)
            .order_by(Exercise.name.asc(), Exercise.id.asc())
        )
        return list(result.all())

    async def get_owned_map(self, user_id: int, ids: set[int]) -> dict[int, Exercise]:
        if not ids:
            return {}
        result = await self.session.scalars(
            select(Exercise).where(Exercise.user_id == user_id, Exercise.id.in_(ids))
        )
        return {exercise.id: exercise for exercise in result.all()}

    async def delete(self, exercise: Exercise) -> None:
        await self.session.delete(exercise)
        await self.session.flush()


class WorkoutRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        user_id: int,
        *,
        day: date,
        started_at: datetime | None,
        ended_at: datetime | None,
        duration_seconds: int | None,
        body_weight_kg: float | None,
        sleep_hours: float | None,
        sleep_quality: int | None,
        notes: str | None,
        sets: list[dict],
    ) -> WorkoutSession:
        session = WorkoutSession(
            user_id=user_id,
            date=day,
            started_at=started_at,
            ended_at=ended_at,
            duration_seconds=duration_seconds,
            body_weight_kg=body_weight_kg,
            sleep_hours=sleep_hours,
            sleep_quality=sleep_quality,
            notes=notes,
            sets=sets,
        )
        self.session.add(session)
        await self.session.flush()
        return session

    async def get(self, session_id: int, user_id: int) -> WorkoutSession | None:
        return await self.session.scalar(
            select(WorkoutSession).where(
                WorkoutSession.id == session_id, WorkoutSession.user_id == user_id
            )
        )

    async def list_for_user(self, user_id: int) -> list[WorkoutSession]:
        result = await self.session.scalars(
            select(WorkoutSession)
            .where(WorkoutSession.user_id == user_id)
            .order_by(WorkoutSession.date.desc(), WorkoutSession.id.desc())
        )
        return list(result.all())

    async def list_before(
        self, user_id: int, *, day: date, session_id: int, limit: int = 3
    ) -> list[WorkoutSession]:
        """Sessions strictly older than (day, session_id), oldest first."""
        older = or_(
            WorkoutSession.date < day,
            and_(WorkoutSession.date == day, WorkoutSession.id < session_id),
        )
        result = await self.session.scalars(
            select(WorkoutSession)
            .where(WorkoutSession.user_id == user_id, older)
            .order_by(WorkoutSession.date.desc(), WorkoutSession.id.desc())
            .limit(limit)
        )
        return list(reversed(list(result.all())))

    async def delete(self, session: WorkoutSession) -> None:
        await self.session.delete(session)
        await self.session.flush()
