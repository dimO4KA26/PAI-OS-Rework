"""Workout business logic: exercises, sessions, review by the AI coach.

Deterministic numbers always come from ``app.core.workouts``. The AI
coach only reads the pre-calculated report; when no AI key is configured
(or the provider fails) the workout is kept untouched and the payload
reports ``ai_available=False`` with the full deterministic summary.
"""

import logging
from datetime import date, datetime
from typing import Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import AIConfigurationError, AIProviderError
from app.core.logging import mask_secrets
from app.core.time import DEFAULT_TIMEZONE, local_today, to_utc, utc_now
from app.core.workouts import compare_sessions, format_ai_report, summarize_session
from app.db.models import Exercise, WorkoutSession
from app.db.repositories import ExerciseRepository, WorkoutRepository

logger = logging.getLogger(__name__)

WORKOUT_COACH_SYSTEM_PROMPT = (
    "Как разбирать каждый мой отчёт:\n"
    "1. Оценка объёма и интенсивности: достаточно ли рабочих подходов на мышечные группы, "
    "нет ли перетренированности (учитывай RIR и сон).\n"
    "2. Прогрессия нагрузок: сравни с прошлыми тренировками (где вырос тоннаж, веса или "
    "повторения, а где начался застой).\n"
    "3. Баланс и техника: укажи на дисбаланс (например, мало тяг по сравнению с жимами) "
    "и прокомментируй мои заметки о самочувствии.\n"
    "4. План на следующую тренировку: дай конкретные рекомендации по весам и повторениям "
    "на следующий раз.\n"
    "Пиши кратко, без воды и общих фраз, используй списки и таблицы."
)


class ExerciseNotFoundError(ValueError):
    """Exercise does not exist inside the owner's scope."""


class ExerciseDuplicateError(ValueError):
    """An exercise with this name already exists for the user."""


class WorkoutNotFoundError(ValueError):
    """Workout session does not exist inside the owner's scope."""


class WorkoutValidationError(ValueError):
    """Session data references exercises the user does not own."""


class TextRouter(Protocol):
    async def text(self, prompt: str, **kwargs: object): ...


def _normalize_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Название упражнения не может быть пустым")
    return cleaned


def _normalize_sets(raw_sets: list[dict]) -> list[dict]:
    normalized = []
    for raw in raw_sets:
        rir = raw.get("rir")
        normalized.append(
            {
                "exercise_id": int(raw["exercise_id"]),
                "reps": int(raw["reps"]),
                "added_weight_kg": float(raw.get("added_weight_kg") or 0.0),
                "rir": float(rir) if rir is not None else None,
            }
        )
    return normalized


def _exercise_meta(exercise: Exercise) -> dict:
    return {
        "name": exercise.name,
        "weight_mode": exercise.weight_mode,
        "muscle_group": exercise.muscle_group,
        "movement_pattern": exercise.movement_pattern,
    }


def _session_dict(row: WorkoutSession) -> dict:
    return {
        "id": row.id,
        "date": row.date.isoformat() if row.date else None,
        "duration_seconds": row.duration_seconds,
        "body_weight_kg": row.body_weight_kg,
        "sleep_hours": row.sleep_hours,
        "sleep_quality": row.sleep_quality,
        "notes": row.notes,
        "sets": list(row.sets or []),
    }


class WorkoutService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        timezone: str = DEFAULT_TIMEZONE,
        ai_router: TextRouter | None = None,
        clock=None,
    ) -> None:
        self.session = session
        self.exercises = ExerciseRepository(session)
        self.workouts = WorkoutRepository(session)
        self.timezone = timezone
        self.ai_router = ai_router
        self.clock = clock or utc_now

    def _now(self) -> datetime:
        return to_utc(self.clock())

    # --- exercises -------------------------------------------------------

    async def create_exercise(
        self,
        user_id: int,
        name: str,
        *,
        weight_mode: str,
        muscle_group: str,
        movement_pattern: str,
    ) -> Exercise:
        cleaned = _normalize_name(name)
        if await self.exercises.get_by_name(user_id, cleaned) is not None:
            raise ExerciseDuplicateError(f"Упражнение «{cleaned}» уже есть")
        try:
            return await self.exercises.create(
                user_id,
                cleaned,
                str(weight_mode),
                str(muscle_group),
                str(movement_pattern),
            )
        except IntegrityError as exc:
            await self.session.rollback()
            raise ExerciseDuplicateError(f"Упражнение «{cleaned}» уже есть") from exc

    async def get_exercise(self, exercise_id: int, user_id: int) -> Exercise:
        exercise = await self.exercises.get(exercise_id, user_id)
        if exercise is None:
            raise ExerciseNotFoundError(f"Exercise {exercise_id} not found")
        return exercise

    async def list_exercises(self, user_id: int) -> list[Exercise]:
        return await self.exercises.list_for_user(user_id)

    async def update_exercise(
        self,
        exercise_id: int,
        user_id: int,
        *,
        fields: dict[str, object],
        provided: set[str],
    ) -> Exercise:
        exercise = await self.get_exercise(exercise_id, user_id)
        if "name" in provided and fields.get("name") is not None:
            cleaned = _normalize_name(str(fields["name"]))
            clash = await self.exercises.get_by_name(user_id, cleaned)
            if clash is not None and clash.id != exercise.id:
                raise ExerciseDuplicateError(f"Упражнение «{cleaned}» уже есть")
            exercise.name = cleaned
        if "weight_mode" in provided and fields.get("weight_mode") is not None:
            exercise.weight_mode = str(fields["weight_mode"])
        if "muscle_group" in provided and fields.get("muscle_group") is not None:
            exercise.muscle_group = str(fields["muscle_group"])
        if "movement_pattern" in provided and fields.get("movement_pattern") is not None:
            exercise.movement_pattern = str(fields["movement_pattern"])
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ExerciseDuplicateError("Упражнение с таким названием уже есть") from exc
        return exercise

    async def delete_exercise(self, exercise_id: int, user_id: int) -> None:
        exercise = await self.get_exercise(exercise_id, user_id)
        await self.exercises.delete(exercise)

    # --- sessions --------------------------------------------------------

    async def _validated_sets(
        self, user_id: int, raw_sets: list[dict]
    ) -> tuple[list[dict], dict[int, Exercise]]:
        normalized = _normalize_sets(raw_sets)
        ids = {item["exercise_id"] for item in normalized}
        owned = await self.exercises.get_owned_map(user_id, ids)
        missing = sorted(ids - owned.keys())
        if missing:
            raise WorkoutValidationError(
                f"Упражнение {missing[0]} не найдено у пользователя"
            )
        return normalized, owned

    async def create_session(self, user_id: int, data: dict) -> dict:
        sets, _owned = await self._validated_sets(user_id, list(data.get("sets") or []))
        day: date = data.get("date") or local_today(self.timezone, self._now())
        row = await self.workouts.create(
            user_id,
            day=day,
            started_at=_aware(data.get("started_at")),
            ended_at=_aware(data.get("ended_at")),
            duration_seconds=data.get("duration_seconds"),
            body_weight_kg=data.get("body_weight_kg"),
            sleep_hours=data.get("sleep_hours"),
            sleep_quality=data.get("sleep_quality"),
            notes=data.get("notes"),
            sets=sets,
        )
        return await self._payload(user_id, row, with_comparison=True)

    async def get_session(self, session_id: int, user_id: int) -> dict:
        row = await self._get_row(session_id, user_id)
        return await self._payload(user_id, row, with_comparison=True)

    async def list_sessions(self, user_id: int) -> list[dict]:
        rows = await self.workouts.list_for_user(user_id)
        meta = await self._meta_map(user_id, rows)
        return [
            self._to_dict(row, summarize_session(_session_dict(row), meta), None)
            for row in rows
        ]

    async def update_session(
        self,
        session_id: int,
        user_id: int,
        *,
        fields: dict[str, object],
        provided: set[str],
    ) -> dict:
        row = await self._get_row(session_id, user_id)
        if "sets" in provided and fields.get("sets") is not None:
            sets, _owned = await self._validated_sets(user_id, list(fields["sets"]))  # type: ignore[arg-type]
            row.sets = sets
        if "date" in provided and fields.get("date") is not None:
            row.date = fields["date"]  # type: ignore[assignment]
        if "started_at" in provided:
            row.started_at = _aware(fields.get("started_at"))  # type: ignore[arg-type]
        if "ended_at" in provided:
            row.ended_at = _aware(fields.get("ended_at"))  # type: ignore[arg-type]
        if "duration_seconds" in provided:
            row.duration_seconds = fields.get("duration_seconds")  # type: ignore[assignment]
        if "body_weight_kg" in provided:
            row.body_weight_kg = fields.get("body_weight_kg")  # type: ignore[assignment]
        if "sleep_hours" in provided:
            row.sleep_hours = fields.get("sleep_hours")  # type: ignore[assignment]
        if "sleep_quality" in provided:
            row.sleep_quality = fields.get("sleep_quality")  # type: ignore[assignment]
        if "notes" in provided:
            row.notes = fields.get("notes")  # type: ignore[assignment]
        await self.session.flush()
        return await self._payload(user_id, row, with_comparison=True)

    async def delete_session(self, session_id: int, user_id: int) -> None:
        row = await self._get_row(session_id, user_id)
        await self.workouts.delete(row)

    async def _get_row(self, session_id: int, user_id: int) -> WorkoutSession:
        row = await self.workouts.get(session_id, user_id)
        if row is None:
            raise WorkoutNotFoundError(f"Workout session {session_id} not found")
        return row

    async def _meta_map(self, user_id: int, rows: list[WorkoutSession]) -> dict[int, dict]:
        ids: set[int] = set()
        for row in rows:
            for raw in row.sets or []:
                if raw.get("exercise_id") is not None:
                    ids.add(int(raw["exercise_id"]))
        owned = await self.exercises.get_owned_map(user_id, ids)
        return {exercise_id: _exercise_meta(ex) for exercise_id, ex in owned.items()}

    async def _context(
        self, user_id: int, row: WorkoutSession
    ) -> tuple[dict, dict]:
        previous = await self.workouts.list_before(
            user_id, day=row.date, session_id=row.id, limit=3
        )
        meta = await self._meta_map(user_id, [row, *previous])
        summary = summarize_session(_session_dict(row), meta)
        previous_summaries = [summarize_session(_session_dict(past), meta) for past in previous]
        comparison = compare_sessions(summary, previous_summaries)
        return summary, comparison

    def _to_dict(self, row: WorkoutSession, summary: dict, comparison: dict | None) -> dict:
        return {
            "id": row.id,
            "date": row.date,
            "started_at": row.started_at,
            "ended_at": row.ended_at,
            "duration_seconds": row.duration_seconds,
            "body_weight_kg": row.body_weight_kg,
            "sleep_hours": row.sleep_hours,
            "sleep_quality": row.sleep_quality,
            "notes": row.notes,
            "sets": list(row.sets or []),
            "summary": summary,
            "comparison": comparison,
            "ai_review": row.ai_review,
            "ai_model": row.ai_model,
            "ai_reviewed_at": row.ai_reviewed_at,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    async def _payload(
        self, user_id: int, row: WorkoutSession, *, with_comparison: bool
    ) -> dict:
        if with_comparison:
            summary, comparison = await self._context(user_id, row)
            return self._to_dict(row, summary, comparison)
        meta = await self._meta_map(user_id, [row])
        return self._to_dict(row, summarize_session(_session_dict(row), meta), None)

    # --- AI coach review ---------------------------------------------------

    async def review_session(self, session_id: int, user_id: int) -> dict:
        """Ask the AI coach; never lose the workout when AI is unavailable."""
        row = await self._get_row(session_id, user_id)
        summary, comparison = await self._context(user_id, row)
        prompt = format_ai_report(summary, comparison)

        if self.ai_router is None:
            payload = self._to_dict(row, summary, comparison)
            payload["ai_available"] = False
            payload["ai_error"] = "AI router is not configured"
            return payload

        try:
            response = await self.ai_router.text(
                prompt, system_prompt=WORKOUT_COACH_SYSTEM_PROMPT
            )
        except (AIConfigurationError, AIProviderError) as exc:
            logger.info("Workout AI review unavailable: %s", mask_secrets(str(exc)))
            payload = self._to_dict(row, summary, comparison)
            payload["ai_available"] = False
            payload["ai_error"] = mask_secrets(str(exc))
            return payload

        review_text = (getattr(response, "text", "") or "").strip()
        if not review_text:
            payload = self._to_dict(row, summary, comparison)
            payload["ai_available"] = False
            payload["ai_error"] = "AI returned an empty review"
            return payload

        row.ai_review = review_text
        row.ai_model = str(getattr(response, "model", "") or "")[:128] or None
        row.ai_reviewed_at = self._now()
        await self.session.flush()

        payload = self._to_dict(row, summary, comparison)
        payload["ai_available"] = True
        payload["ai_error"] = None
        return payload


def _aware(value: object) -> datetime | None:
    if value is None:
        return None
    return to_utc(value)  # type: ignore[arg-type]
