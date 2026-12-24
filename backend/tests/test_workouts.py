"""Workouts: exercise/session CRUD, deterministic analytics, AI coach review."""

import os
import sqlite3
import subprocess
import sys

import httpx
import pytest

from app.ai import AIConfigurationError, AIProviderError, AIResponse, AIRole
from app.core.config import PROJECT_ROOT, Settings
from app.core.time import local_today
from app.core.workouts import (
    compare_sessions,
    effective_weight_kg,
    format_ai_report,
    summarize_session,
)
from app.db import session_scope
from app.db.repositories import ExerciseRepository, UserRepository
from app.main import create_app
from app.services.workouts import (
    WORKOUT_COACH_SYSTEM_PROMPT,
    WorkoutService,
    WorkoutValidationError,
)

EXPECTED_COACH_PROMPT = (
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


class FakeRouter:
    def __init__(self, text="Разбор тренировки готов", error=None):
        self.text_value = text
        self.error = error
        self.prompts = []

    async def text(self, prompt, system_prompt=None, **kwargs):
        self.prompts.append((prompt, system_prompt))
        if self.error is not None:
            raise self.error
        return AIResponse(self.text_value, "gemini-test", "text-test", AIRole.text)


def make_app(database):
    return create_app(Settings(telegram_bot_token="bot-token", owner_telegram_id=123), database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


def meta(name, weight_mode, muscle_group, movement_pattern):
    return {
        "name": name,
        "weight_mode": weight_mode,
        "muscle_group": muscle_group,
        "movement_pattern": movement_pattern,
    }


def build_session(day, sets, body_weight_kg=80.0, **extra):
    session = {
        "id": extra.pop("id", None),
        "date": day,
        "body_weight_kg": body_weight_kg,
        "sleep_hours": 7.5,
        "sleep_quality": 4,
        "notes": "Спина ок",
        "duration_seconds": 3600,
        "sets": sets,
    }
    session.update(extra)
    return session


# --- pure core: effective weight -----------------------------------------


def test_effective_weight_all_modes():
    # bodyweight: body weight itself, never invented when missing
    assert effective_weight_kg("bodyweight", 80.0, 0.0) == 80.0
    assert effective_weight_kg("bodyweight", None, 0.0) is None
    # weighted: body + added, or None (added recorded separately) w/o body
    assert effective_weight_kg("weighted", 80.0, 10.0) == 90.0
    assert effective_weight_kg("weighted", None, 10.0) is None
    # assisted: body - assistance, floored at zero
    assert effective_weight_kg("assisted", 80.0, 20.0) == 60.0
    assert effective_weight_kg("assisted", 80.0, 100.0) == 0.0
    assert effective_weight_kg("assisted", None, 20.0) is None
    # external: added weight as-is
    assert effective_weight_kg("external", 80.0, 25.0) == 25.0
    assert effective_weight_kg("external", None, 25.0) == 25.0


def test_summarize_groups_pull_push_rir_and_recovery():
    exercises = {
        1: meta("Жим лёжа", "external", "chest", "push"),
        2: meta("Тяга", "external", "back", "pull"),
        3: meta("Присед", "external", "legs", "legs"),
    }
    session = build_session(
        "2026-12-24",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 20.0, "rir": 2},
            {"exercise_id": 1, "reps": 8, "added_weight_kg": 20.0, "rir": None},
            {"exercise_id": 1, "reps": 8, "added_weight_kg": 20.0, "rir": 4},
            {"exercise_id": 1, "reps": 6, "added_weight_kg": 20.0, "rir": None},
            {"exercise_id": 2, "reps": 10, "added_weight_kg": 30.0, "rir": 3},
            {"exercise_id": 3, "reps": 5, "added_weight_kg": 40.0, "rir": None},
        ],
    )
    summary = summarize_session(session, exercises)

    assert summary["total_sets"] == 6
    assert summary["total_reps"] == 47
    assert summary["tonnage_kg"] == 20 * 10 + 20 * 8 + 20 * 8 + 20 * 6 + 30 * 10 + 40 * 5
    assert summary["tonnage_complete"] is True
    assert summary["sets_by_muscle_group"]["chest"] == 4
    assert summary["sets_by_muscle_group"]["back"] == 1
    assert summary["sets_by_muscle_group"]["legs"] == 1
    assert summary["sets_by_muscle_group"]["shoulders"] == 0

    pull_push = summary["pull_push"]
    assert pull_push["push_sets"] == 4
    assert pull_push["pull_sets"] == 1
    assert pull_push["ratio"] == 0.25
    assert pull_push["imbalance"] is True
    assert "Тяговых" in pull_push["imbalance_reason"]

    assert summary["avg_rir"] == 3.0  # (2 + 4 + 3) / 3, None values skipped
    assert summary["rir_sets_count"] == 3
    assert summary["recovery"]["sleep_hours"] == 7.5
    assert summary["recovery"]["sleep_quality"] == 4
    assert summary["recovery"]["notes"] == "Спина ок"

    press = next(item for item in summary["exercises"] if item["exercise_id"] == 1)
    assert press["tonnage_kg"] == 640.0
    assert press["max_effective_weight_kg"] == 20.0
    assert press["best_reps"] == 10
    assert press["sets"][0]["effective_weight_kg"] == 20.0


def test_summarize_without_body_weight_keeps_added_separately():
    exercises = {
        1: meta("Отжимания с весом", "weighted", "chest", "push"),
        2: meta("Подтягивания", "bodyweight", "back", "pull"),
        3: meta("Тяга лёжа", "assisted", "back", "pull"),
    }
    session = build_session(
        "2026-12-24",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 10.0, "rir": None},
            {"exercise_id": 2, "reps": 12, "added_weight_kg": 0.0, "rir": None},
            {"exercise_id": 3, "reps": 8, "added_weight_kg": 20.0, "rir": None},
        ],
        body_weight_kg=None,
    )
    summary = summarize_session(session, exercises)

    assert summary["tonnage_kg"] is None
    assert summary["tonnage_complete"] is False
    assert summary["total_reps"] == 30  # reps still counted honestly

    by_id = {item["exercise_id"]: item for item in summary["exercises"]}
    assert by_id[1]["tonnage_kg"] is None
    assert by_id[1]["max_effective_weight_kg"] is None
    assert by_id[1]["max_added_weight_kg"] == 10.0
    assert by_id[1]["added_tonnage_kg"] == 100.0
    assert by_id[2]["tonnage_kg"] is None
    assert by_id[3]["tonnage_kg"] is None
    assert by_id[3]["max_added_weight_kg"] == 20.0


def test_summarize_with_body_weight_modes():
    exercises = {
        1: meta("Отжимания с весом", "weighted", "chest", "push"),
        2: meta("Подтягивания", "bodyweight", "back", "pull"),
        3: meta("Тяга лёжа", "assisted", "back", "pull"),
    }
    session = build_session(
        "2026-12-24",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 10.0, "rir": None},
            {"exercise_id": 2, "reps": 12, "added_weight_kg": 0.0, "rir": None},
            {"exercise_id": 3, "reps": 8, "added_weight_kg": 20.0, "rir": None},
        ],
        body_weight_kg=80.0,
    )
    summary = summarize_session(session, exercises)
    by_id = {item["exercise_id"]: item for item in summary["exercises"]}
    assert by_id[1]["tonnage_kg"] == 900.0  # (80 + 10) * 10
    assert by_id[2]["tonnage_kg"] == 960.0  # 80 * 12
    assert by_id[3]["tonnage_kg"] == 480.0  # (80 - 20) * 8
    assert summary["tonnage_kg"] == 2340.0


def test_compare_statuses_against_previous_sessions():
    exercises = {
        1: meta("Жим лёжа", "external", "chest", "push"),
        2: meta("Тяга", "external", "back", "pull"),
        3: meta("Присед", "external", "legs", "legs"),
        4: meta("Подтягивания", "bodyweight", "back", "pull"),
    }

    def session(day, sets, sid):
        return summarize_session(build_session(day, sets, id=sid), exercises)

    first = session(
        "2026-12-01",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 20.0, "rir": None},
            {"exercise_id": 3, "reps": 8, "added_weight_kg": 40.0, "rir": None},
        ],
        1,
    )
    second = session(
        "2026-12-08",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 22.0, "rir": None},
            {"exercise_id": 2, "reps": 10, "added_weight_kg": 30.0, "rir": None},
        ],
        2,
    )
    third = session(
        "2026-12-15",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 22.0, "rir": None},
            {"exercise_id": 3, "reps": 8, "added_weight_kg": 35.0, "rir": None},
        ],
        3,
    )
    current = session(
        "2026-12-22",
        [
            {"exercise_id": 1, "reps": 10, "added_weight_kg": 22.0, "rir": None},
            {"exercise_id": 2, "reps": 12, "added_weight_kg": 30.0, "rir": None},
            {"exercise_id": 3, "reps": 8, "added_weight_kg": 30.0, "rir": None},
            {"exercise_id": 4, "reps": 5, "added_weight_kg": 0.0, "rir": None},
        ],
        4,
    )

    comparison = compare_sessions(current, [first, second, third])
    assert comparison["previous_session_date"] == "2026-12-15"
    assert comparison["previous_session_id"] == 3
    assert comparison["tonnage_delta_kg"] == 1220.0 - 500.0

    by_id = {item["exercise_id"]: item for item in comparison["exercises"]}
    assert by_id[1]["status"] == "plateau"  # same as most recent (3rd) session
    assert by_id[1]["previous_date"] == "2026-12-15"
    assert by_id[2]["status"] == "improving"  # 300 -> 360 kg, found in 2nd session
    assert by_id[2]["previous_date"] == "2026-12-08"
    assert by_id[2]["tonnage_delta_kg"] == 60.0
    assert by_id[2]["best_reps_delta"] == 2
    assert by_id[3]["status"] == "declining"  # 280 -> 240 kg
    assert by_id[3]["previous_date"] == "2026-12-15"
    assert by_id[4]["status"] == "first_time"
    assert by_id[4]["previous_date"] is None
    assert by_id[4]["tonnage_delta_kg"] is None


def test_compare_without_previous_is_first_time():
    exercises = {1: meta("Жим лёжа", "external", "chest", "push")}
    current = summarize_session(
        build_session(
            "2026-12-24",
            [{"exercise_id": 1, "reps": 10, "added_weight_kg": 20.0, "rir": None}],
        ),
        exercises,
    )
    comparison = compare_sessions(current, [])
    assert comparison["previous_session_date"] is None
    assert comparison["exercises"][0]["status"] == "first_time"


def test_format_ai_report_contains_tables():
    exercises = {
        1: meta("Жим лёжа", "external", "chest", "push"),
        2: meta("Тяга", "external", "back", "pull"),
    }
    current = summarize_session(
        build_session(
            "2026-12-24",
            [
                {"exercise_id": 1, "reps": 10, "added_weight_kg": 25.0, "rir": 2},
                {"exercise_id": 2, "reps": 10, "added_weight_kg": 30.0, "rir": 3},
            ],
        ),
        exercises,
    )
    report = format_ai_report(current, compare_sessions(current, []))
    assert "Жим лёжа" in report
    assert "| chest | 1 |" in report
    assert "| back | 1 |" in report
    assert "pull/push: 1" in report
    assert "Средний RIR: 2.5" in report
    assert "Сон (часы): 7.5" in report
    assert "Спина ок" in report
    assert "first_time" in report


# --- API: exercises --------------------------------------------------------


async def create_exercise_via_api(client, headers, exercise_id_name="Жим лёжа", **overrides):
    payload = {
        "name": exercise_id_name,
        "weight_mode": "external",
        "muscle_group": "chest",
        "movement_pattern": "push",
    }
    payload.update(overrides)
    response = await client.post("/api/v1/workouts/exercises", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_exercises_api_crud_duplicate_empty_and_isolation(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/workouts/exercises")).status_code == 401

        created = await create_exercise_via_api(client, headers)
        exercise_id = created["id"]
        assert created["name"] == "Жим лёжа"
        assert created["weight_mode"] == "external"

        duplicate = await client.post(
            "/api/v1/workouts/exercises",
            json={
                "name": "  Жим лёжа  ",
                "weight_mode": "weighted",
                "muscle_group": "chest",
                "movement_pattern": "push",
            },
            headers=headers,
        )
        assert duplicate.status_code == 409

        empty = await client.post(
            "/api/v1/workouts/exercises",
            json={
                "name": "   ",
                "weight_mode": "external",
                "muscle_group": "chest",
                "movement_pattern": "push",
            },
            headers=headers,
        )
        assert empty.status_code == 422

        bad_mode = await client.post(
            "/api/v1/workouts/exercises",
            json={
                "name": "Что-то",
                "weight_mode": "machine",
                "muscle_group": "chest",
                "movement_pattern": "push",
            },
            headers=headers,
        )
        assert bad_mode.status_code == 422

        second = await create_exercise_via_api(
            client, headers, "Тяга штанги", muscle_group="back", movement_pattern="pull"
        )

        clash = await client.patch(
            f"/api/v1/workouts/exercises/{second['id']}",
            json={"name": "Жим лёжа"},
            headers=headers,
        )
        assert clash.status_code == 409

        patched = await client.patch(
            f"/api/v1/workouts/exercises/{second['id']}",
            json={"name": "  Тяга гантели "},
            headers=headers,
        )
        assert patched.status_code == 200
        assert patched.json()["name"] == "Тяга гантели"

        listing = await client.get("/api/v1/workouts/exercises", headers=headers)
        assert listing.status_code == 200
        assert {item["id"] for item in listing.json()} == {exercise_id, second["id"]}

        # Another user's exercise is invisible: 404 for read/patch/delete.
        async with session_scope(database) as session:
            other = await UserRepository(session).get_or_create(456)
            foreign = await ExerciseRepository(session).create(
                other.id, "Чужое упражнение", "external", "legs", "legs"
            )
            foreign_id = foreign.id

        assert (
            await client.get(f"/api/v1/workouts/exercises/{foreign_id}", headers=headers)
        ).status_code == 404
        assert (
            await client.patch(
                f"/api/v1/workouts/exercises/{foreign_id}",
                json={"name": "Взлом"},
                headers=headers,
            )
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/workouts/exercises/{foreign_id}", headers=headers)
        ).status_code == 404

        deleted = await client.delete(
            f"/api/v1/workouts/exercises/{second['id']}", headers=headers
        )
        assert deleted.status_code == 204
        assert (
            await client.get(f"/api/v1/workouts/exercises/{second['id']}", headers=headers)
        ).status_code == 404


# --- API: sessions ---------------------------------------------------------


async def seed_two_exercises(client, headers):
    bench = await create_exercise_via_api(client, headers, "Жим лёжа")
    pullup = await create_exercise_via_api(
        client,
        headers,
        "Подтягивания",
        weight_mode="bodyweight",
        muscle_group="back",
        movement_pattern="pull",
    )
    return bench, pullup


@pytest.mark.asyncio
async def test_sessions_api_crud_summary_and_validation(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        bench, pullup = await seed_two_exercises(client, headers)

        created = await client.post(
            "/api/v1/workouts/sessions",
            json={
                "date": "2026-12-24",
                "body_weight_kg": 80,
                "sleep_hours": 7.5,
                "sleep_quality": 4,
                "notes": "Плечо побаливает",
                "duration_seconds": 3600,
                "sets": [
                    {"exercise_id": bench["id"], "reps": 10, "added_weight_kg": 20, "rir": 2},
                    {"exercise_id": bench["id"], "reps": 8, "added_weight_kg": 20, "rir": 1},
                    {"exercise_id": pullup["id"], "reps": 12, "rir": 3},
                ],
            },
            headers=headers,
        )
        assert created.status_code == 201, created.text
        payload = created.json()
        session_id = payload["id"]
        assert payload["date"] == "2026-12-24"
        summary = payload["summary"]
        assert summary["tonnage_kg"] == 360.0 + 960.0
        assert summary["sets_by_muscle_group"]["chest"] == 2
        assert summary["sets_by_muscle_group"]["back"] == 1
        assert summary["pull_push"]["ratio"] == 0.5
        assert summary["pull_push"]["imbalance"] is False
        assert summary["avg_rir"] == 2.0
        assert summary["recovery"]["notes"] == "Плечо побаливает"
        assert payload["comparison"]["exercises"][0]["status"] == "first_time"

        # Default date is today in Europe/Chisinau.
        defaulted = await client.post(
            "/api/v1/workouts/sessions",
            json={"sets": [{"exercise_id": bench["id"], "reps": 5, "added_weight_kg": 10}]},
            headers=headers,
        )
        assert defaulted.status_code == 201, defaulted.text
        assert defaulted.json()["date"] == local_today().isoformat()

        # Validation: every bad field is a 422, nothing is stored.
        invalid_payloads = [
            {"sets": [{"exercise_id": bench["id"], "reps": 0}]},
            {"sets": [{"exercise_id": bench["id"], "reps": -1}]},
            {"sets": [{"exercise_id": bench["id"], "reps": 5, "rir": 11}]},
            {"sets": [{"exercise_id": bench["id"], "reps": 5, "rir": -1}]},
            {"sets": [{"exercise_id": bench["id"], "reps": 5, "added_weight_kg": -1}]},
            {"sleep_quality": 6, "sets": []},
            {"sleep_quality": 0, "sets": []},
            {"sleep_hours": 25, "sets": []},
            {"sleep_hours": -1, "sets": []},
            {"body_weight_kg": 0, "sets": []},
            {"sets": [{"exercise_id": 999999, "reps": 5}]},
        ]
        for invalid in invalid_payloads:
            response = await client.post(
                "/api/v1/workouts/sessions", json=invalid, headers=headers
            )
            assert response.status_code == 422, (invalid, response.text)

        # Another user's exercise in sets is rejected as well.
        async with session_scope(database) as session:
            other = await UserRepository(session).get_or_create(456)
            foreign = await ExerciseRepository(session).create(
                other.id, "Чужое", "external", "legs", "legs"
            )
            foreign_id = foreign.id
        foreign_response = await client.post(
            "/api/v1/workouts/sessions",
            json={"sets": [{"exercise_id": foreign_id, "reps": 5}]},
            headers=headers,
        )
        assert foreign_response.status_code == 422

        # Patch replaces notes/sets and the summary is recalculated.
        patched = await client.patch(
            f"/api/v1/workouts/sessions/{session_id}",
            json={
                "notes": "Стало лучше",
                "sets": [
                    {"exercise_id": bench["id"], "reps": 10, "added_weight_kg": 25, "rir": 2}
                ],
            },
            headers=headers,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["notes"] == "Стало лучше"
        assert patched.json()["summary"]["tonnage_kg"] == 250.0

        bad_patch = await client.patch(
            f"/api/v1/workouts/sessions/{session_id}",
            json={"sets": [{"exercise_id": foreign_id, "reps": 5}]},
            headers=headers,
        )
        assert bad_patch.status_code == 422

        listing = await client.get("/api/v1/workouts/sessions", headers=headers)
        assert listing.status_code == 200
        by_id = {item["id"]: item for item in listing.json()}
        assert set(by_id) == {session_id, defaulted.json()["id"]}
        assert by_id[session_id]["summary"]["total_sets"] == 1
        assert by_id[session_id]["comparison"] is None

        assert (
            await client.get("/api/v1/workouts/sessions/999999", headers=headers)
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/workouts/sessions/{session_id}", headers=headers)
        ).status_code == 204
        assert (
            await client.get(f"/api/v1/workouts/sessions/{session_id}", headers=headers)
        ).status_code == 404


@pytest.mark.asyncio
async def test_session_service_rejects_foreign_exercise(database):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        other = await UserRepository(session).get_or_create(456)
        foreign = await ExerciseRepository(session).create(
            other.id, "Чужое", "external", "legs", "legs"
        )
        service = WorkoutService(session)
        with pytest.raises(WorkoutValidationError):
            await service.create_session(
                owner.id,
                {
                    "date": None,
                    "sets": [{"exercise_id": foreign.id, "reps": 5}],
                },
            )


# --- AI coach review -------------------------------------------------------


async def seed_review_sessions(client, headers):
    bench = await create_exercise_via_api(client, headers, "Жим лёжа")
    row = await create_exercise_via_api(
        client, headers, "Тяга гантели", muscle_group="back", movement_pattern="pull"
    )
    first = await client.post(
        "/api/v1/workouts/sessions",
        json={
            "date": "2026-12-20",
            "sets": [{"exercise_id": bench["id"], "reps": 10, "added_weight_kg": 20}],
        },
        headers=headers,
    )
    assert first.status_code == 201, first.text
    second = await client.post(
        "/api/v1/workouts/sessions",
        json={
            "date": "2026-12-24",
            "sleep_hours": 7,
            "sleep_quality": 4,
            "notes": "Спина ок, плечо слабо",
            "sets": [
                {"exercise_id": bench["id"], "reps": 10, "added_weight_kg": 25, "rir": 2},
                {"exercise_id": bench["id"], "reps": 10, "added_weight_kg": 25, "rir": 2},
                {"exercise_id": row["id"], "reps": 10, "added_weight_kg": 30, "rir": 3},
            ],
        },
        headers=headers,
    )
    assert second.status_code == 201, second.text
    return second.json()["id"]


@pytest.mark.asyncio
async def test_ai_coach_review_exact_prompt_and_saved(database, sign_init_data):
    app = make_app(database)
    router = FakeRouter("Жим вырос, тяг мало — добавь тягу.")
    app.state.ai_router = router
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        session_id = await seed_review_sessions(client, headers)

        reviewed = await client.post(
            f"/api/v1/workouts/sessions/{session_id}/review", headers=headers
        )
        assert reviewed.status_code == 200, reviewed.text
        payload = reviewed.json()
        assert payload["ai_available"] is True
        assert payload["ai_review"] == "Жим вырос, тяг мало — добавь тягу."
        assert payload["ai_model"] == "text-test"
        assert payload["ai_reviewed_at"] is not None
        assert payload["summary"]["tonnage_kg"] == 800.0
        statuses = {
            item["exercise_id"]: item["status"] for item in payload["comparison"]["exercises"]
        }
        assert "improving" in statuses.values()

        assert len(router.prompts) == 1
        prompt, system_prompt = router.prompts[0]
        assert system_prompt == EXPECTED_COACH_PROMPT
        assert WORKOUT_COACH_SYSTEM_PROMPT == EXPECTED_COACH_PROMPT
        assert "Жим лёжа" in prompt
        assert "| chest | 2 |" in prompt
        assert "| back | 1 |" in prompt
        assert "pull/push: 0.5" in prompt
        assert "Средний RIR: 2.33" in prompt
        assert "Сон (часы): 7" in prompt
        assert "Качество сна (1-5): 4" in prompt
        assert "Спина ок, плечо слабо" in prompt
        assert "2026-12-20" in prompt
        assert "improving" in prompt

        # The review is stored on the session itself.
        fetched = await client.get(f"/api/v1/workouts/sessions/{session_id}", headers=headers)
        assert fetched.json()["ai_review"] == payload["ai_review"]
        assert fetched.json()["ai_model"] == "text-test"

        missing = await client.post(
            "/api/v1/workouts/sessions/999999/review", headers=headers
        )
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_ai_coach_fallback_keeps_workout(database, sign_init_data):
    # Provider errors at the service level: deterministic payload, no loss.
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        session_id = await seed_review_sessions(client, headers)

    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        for error in (
            AIConfigurationError("Gemini API key is not configured"),
            AIProviderError("gemini", "transport failed", retryable=True),
        ):
            service = WorkoutService(session, ai_router=FakeRouter(error=error))
            result = await service.review_session(session_id, owner.id)
            assert result["ai_available"] is False
            assert result["ai_review"] is None
            assert result["summary"]["tonnage_kg"] == 800.0
            assert result["comparison"]["previous_session_date"] == "2026-12-20"

        no_router = WorkoutService(session, ai_router=None)
        result = await no_router.review_session(session_id, owner.id)
        assert result["ai_available"] is False

    # API level without any AI key configured in settings.
    app2 = make_app(database)
    transport2 = httpx.ASGITransport(app=app2)
    async with httpx.AsyncClient(transport=transport2, base_url="http://test") as client:
        reviewed = await client.post(
            f"/api/v1/workouts/sessions/{session_id}/review", headers=headers
        )
        assert reviewed.status_code == 200, reviewed.text
        payload = reviewed.json()
        assert payload["ai_available"] is False
        assert payload["summary"]["tonnage_kg"] == 800.0

        fetched = await client.get(f"/api/v1/workouts/sessions/{session_id}", headers=headers)
        assert fetched.status_code == 200
        assert fetched.json()["ai_review"] is None


# --- migration -------------------------------------------------------------


def run_alembic(database: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{database}"}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(PROJECT_ROOT / "backend/alembic.ini"), *args],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def _workout_session_columns(database: str) -> set[str]:
    with sqlite3.connect(database) as connection:
        return {
            row[1] for row in connection.execute("PRAGMA table_info(workout_sessions)")
        }


def test_workout_ai_columns_migration_upgrade_downgrade(tmp_path):
    database = str(tmp_path / "workout_migration.db")
    run_alembic(database, "upgrade", "head")
    columns = _workout_session_columns(database)
    assert {"ai_review", "ai_model", "ai_reviewed_at"} <= columns

    run_alembic(database, "downgrade", "0001_initial")
    columns = _workout_session_columns(database)
    assert "ai_review" not in columns
    assert "ai_model" not in columns
    assert "ai_reviewed_at" not in columns
    assert "sets" in columns  # the table itself survives the downgrade

    run_alembic(database, "upgrade", "head")
    columns = _workout_session_columns(database)
    assert {"ai_review", "ai_model", "ai_reviewed_at"} <= columns
