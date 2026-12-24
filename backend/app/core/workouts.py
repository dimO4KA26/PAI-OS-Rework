"""Pure deterministic workout analytics: no AI, no database access.

The service layer feeds plain dicts in (session rows and an exercise
metadata map) and gets ready-to-display summaries back:

- effective weight per set, honouring the exercise ``weight_mode``;
- working sets per muscle group and movement pattern;
- the pull:push balance with an imbalance flag;
- average RIR and the recovery context (sleep, notes);
- per-exercise deltas against the previous sessions.

Unknown inputs are never invented: when the body weight is missing, the
tonnage of bodyweight/weighted/assisted sets stays ``None`` and only the
added weight is recorded separately.
"""

MUSCLE_GROUPS = ("chest", "back", "shoulders", "arms", "legs", "core")
MOVEMENT_PATTERNS = ("push", "pull", "legs", "core")

# Tonnage changes within this percent band count as a plateau.
_PLATEAU_PERCENT = 2.0


def _number(value: object) -> float | None:
    if value is None:
        return None
    return float(value)  # type: ignore[arg-type]


def effective_weight_kg(
    weight_mode: str | None,
    body_weight_kg: float | None,
    added_weight_kg: float | None,
) -> float | None:
    """Weight a set's tonnage is calculated with, by exercise mode.

    - ``bodyweight``: the body weight itself (``None`` when unknown).
    - ``weighted``: body weight plus added weight (``None`` when the body
      weight is unknown; the added weight is then only recorded separately).
    - ``assisted``: body weight minus the assistance, floored at zero
      (``None`` when the body weight is unknown).
    - ``external``: the added weight (e.g. a dumbbell in each hand, a sled).
    """
    added = float(added_weight_kg or 0.0)
    if weight_mode == "bodyweight":
        return _number(body_weight_kg)
    if weight_mode == "weighted":
        body = _number(body_weight_kg)
        return body + added if body is not None else None
    if weight_mode == "assisted":
        body = _number(body_weight_kg)
        return max(0.0, body - added) if body is not None else None
    if weight_mode == "external":
        return added
    return None


def _exercise_row(exercise_id: int, meta: dict | None, session: dict) -> dict:
    meta = meta or {}
    return {
        "exercise_id": exercise_id,
        "name": meta.get("name") or f"Упражнение #{exercise_id}",
        "weight_mode": meta.get("weight_mode"),
        "muscle_group": meta.get("muscle_group"),
        "movement_pattern": meta.get("movement_pattern"),
        "sets_count": 0,
        "total_reps": 0,
        "best_reps": 0,
        "tonnage_kg": 0.0,
        "known_sets": 0,
        "max_effective_weight_kg": None,
        "max_added_weight_kg": 0.0,
        "added_tonnage_kg": 0.0,
        "rir_sum": 0.0,
        "rir_count": 0,
        "sets": [],
    }


def summarize_session(session: dict, exercises: dict[int, dict]) -> dict:
    """Deterministic summary of one workout session.

    ``session`` is a plain dict with ``date``, ``body_weight_kg``,
    ``sleep_hours``, ``sleep_quality``, ``notes``, ``duration_seconds``
    and ``sets`` (``[{exercise_id, reps, added_weight_kg, rir}]``).
    ``exercises`` maps exercise id to its metadata dict; ids missing from
    the map (deleted exercises) keep their sets typed as unknown.
    """
    body_weight = session.get("body_weight_kg")
    raw_sets = session.get("sets") or []

    by_exercise: dict[int, dict] = {}
    sets_by_muscle_group = {group: 0 for group in MUSCLE_GROUPS}
    sets_by_movement = {pattern: 0 for pattern in MOVEMENT_PATTERNS}
    total_reps = 0
    tonnage = 0.0
    known_sets = 0
    rir_sum = 0.0
    rir_count = 0

    for raw in raw_sets:
        exercise_id = int(raw.get("exercise_id") or 0)
        reps = int(raw.get("reps") or 0)
        added = float(raw.get("added_weight_kg") or 0.0)
        rir = _number(raw.get("rir"))

        row = by_exercise.get(exercise_id)
        if row is None:
            row = _exercise_row(exercise_id, exercises.get(exercise_id), session)
            by_exercise[exercise_id] = row

        effective = effective_weight_kg(row["weight_mode"], body_weight, added)
        row["sets"].append(
            {
                "exercise_id": exercise_id,
                "reps": reps,
                "added_weight_kg": added,
                "rir": rir,
                "effective_weight_kg": effective,
            }
        )
        row["sets_count"] += 1
        row["total_reps"] += reps
        row["best_reps"] = max(row["best_reps"], reps)
        row["max_added_weight_kg"] = max(row["max_added_weight_kg"], added)
        row["added_tonnage_kg"] += added * reps
        if rir is not None:
            row["rir_sum"] += rir
            row["rir_count"] += 1
            rir_sum += rir
            rir_count += 1
        if effective is not None:
            row["known_sets"] += 1
            row["tonnage_kg"] += effective * reps
            current_max = row["max_effective_weight_kg"]
            row["max_effective_weight_kg"] = (
                effective if current_max is None else max(current_max, effective)
            )
            tonnage += effective * reps
            known_sets += 1
        if row["muscle_group"] in sets_by_muscle_group:
            sets_by_muscle_group[row["muscle_group"]] += 1
        if row["movement_pattern"] in sets_by_movement:
            sets_by_movement[row["movement_pattern"]] += 1
        total_reps += reps

    exercise_rows = []
    for row in by_exercise.values():
        exercise_rows.append(
            {
                "exercise_id": row["exercise_id"],
                "name": row["name"],
                "weight_mode": row["weight_mode"],
                "muscle_group": row["muscle_group"],
                "movement_pattern": row["movement_pattern"],
                "sets_count": row["sets_count"],
                "total_reps": row["total_reps"],
                "best_reps": row["best_reps"],
                "tonnage_kg": row["tonnage_kg"] if row["known_sets"] else None,
                "max_effective_weight_kg": row["max_effective_weight_kg"],
                "max_added_weight_kg": row["max_added_weight_kg"],
                "added_tonnage_kg": row["added_tonnage_kg"],
                "avg_rir": (row["rir_sum"] / row["rir_count"]) if row["rir_count"] else None,
                "sets": row["sets"],
            }
        )

    push_sets = sets_by_movement["push"]
    pull_sets = sets_by_movement["pull"]
    imbalance = push_sets > 0 and pull_sets * 2 < push_sets
    imbalance_reason = None
    if imbalance:
        imbalance_reason = (
            "Нет тяговых подходов при жимовых"
            if pull_sets == 0
            else "Тяговых подходов меньше половины от жимовых"
        )

    day = session.get("date")
    return {
        "session_id": session.get("id"),
        "date": day.isoformat() if hasattr(day, "isoformat") else day,
        "total_sets": len(raw_sets),
        "total_reps": total_reps,
        "tonnage_kg": tonnage if known_sets else None,
        "tonnage_complete": known_sets == len(raw_sets),
        "sets_by_muscle_group": sets_by_muscle_group,
        "sets_by_movement_pattern": sets_by_movement,
        "pull_push": {
            "push_sets": push_sets,
            "pull_sets": pull_sets,
            "legs_sets": sets_by_movement["legs"],
            "core_sets": sets_by_movement["core"],
            "ratio": (pull_sets / push_sets) if push_sets else None,
            "imbalance": imbalance,
            "imbalance_reason": imbalance_reason,
        },
        "avg_rir": (rir_sum / rir_count) if rir_count else None,
        "rir_sets_count": rir_count,
        "recovery": {
            "sleep_hours": session.get("sleep_hours"),
            "sleep_quality": session.get("sleep_quality"),
            "notes": session.get("notes"),
            "body_weight_kg": body_weight,
            "duration_seconds": session.get("duration_seconds"),
        },
        "exercises": exercise_rows,
    }


def _max_weight(stats: dict) -> float:
    """Best comparable max weight: effective when known, else added weight."""
    effective = stats.get("max_effective_weight_kg")
    if effective is not None:
        return float(effective)
    return float(stats.get("max_added_weight_kg") or 0.0)


def _status(current: dict, previous: dict) -> str:
    """Classify progress by the strongest comparable metric available."""
    current_tonnage = current.get("tonnage_kg")
    previous_tonnage = previous.get("tonnage_kg")
    if current_tonnage is not None and previous_tonnage is not None:
        if previous_tonnage > 0:
            percent = (float(current_tonnage) - float(previous_tonnage)) * 100 / float(
                previous_tonnage
            )
            if percent > _PLATEAU_PERCENT:
                return "improving"
            if percent < -_PLATEAU_PERCENT:
                return "declining"
            return "plateau"
        return "improving" if float(current_tonnage) > 0 else "plateau"

    weight_delta = _max_weight(current) - _max_weight(previous)
    if weight_delta > 0:
        return "improving"
    if weight_delta < 0:
        return "declining"
    reps_delta = int(current.get("best_reps") or 0) - int(previous.get("best_reps") or 0)
    if reps_delta > 0:
        return "improving"
    if reps_delta < 0:
        return "declining"
    return "plateau"


def compare_sessions(current: dict, previous: list[dict]) -> dict:
    """Compare a session summary with previous summaries (oldest first).

    Each exercise is compared with its most recent previous occurrence.
    Exercises seen for the first time get the ``first_time`` status.
    """
    previous_session = previous[-1] if previous else None

    tonnage_delta = None
    tonnage_percent = None
    if previous_session is not None:
        current_tonnage = current.get("tonnage_kg")
        previous_tonnage = previous_session.get("tonnage_kg")
        if current_tonnage is not None and previous_tonnage is not None:
            tonnage_delta = float(current_tonnage) - float(previous_tonnage)
            if float(previous_tonnage) > 0:
                tonnage_percent = tonnage_delta * 100 / float(previous_tonnage)

    comparisons = []
    for stats in current.get("exercises", []):
        exercise_id = stats["exercise_id"]
        found = None
        found_date = None
        for summary in reversed(previous):
            for past in summary.get("exercises", []):
                if past["exercise_id"] == exercise_id:
                    found = past
                    found_date = summary.get("date")
                    break
            if found is not None:
                break

        if found is None:
            comparisons.append(
                {
                    "exercise_id": exercise_id,
                    "name": stats["name"],
                    "status": "first_time",
                    "previous_date": None,
                    "tonnage_kg": stats.get("tonnage_kg"),
                    "previous_tonnage_kg": None,
                    "tonnage_delta_kg": None,
                    "max_weight_kg": _max_weight(stats),
                    "previous_max_weight_kg": None,
                    "max_weight_delta_kg": None,
                    "best_reps": stats.get("best_reps"),
                    "previous_best_reps": None,
                    "best_reps_delta": None,
                    "total_reps": stats.get("total_reps"),
                    "previous_total_reps": None,
                    "total_reps_delta": None,
                }
            )
            continue

        both_tonnage = (
            stats.get("tonnage_kg") is not None and found.get("tonnage_kg") is not None
        )
        comparisons.append(
            {
                "exercise_id": exercise_id,
                "name": stats["name"],
                "status": _status(stats, found),
                "previous_date": found_date,
                "tonnage_kg": stats.get("tonnage_kg"),
                "previous_tonnage_kg": found.get("tonnage_kg"),
                "tonnage_delta_kg": (
                    float(stats["tonnage_kg"]) - float(found["tonnage_kg"])
                    if both_tonnage
                    else None
                ),
                "max_weight_kg": _max_weight(stats),
                "previous_max_weight_kg": _max_weight(found),
                "max_weight_delta_kg": _max_weight(stats) - _max_weight(found),
                "best_reps": stats.get("best_reps"),
                "previous_best_reps": found.get("best_reps"),
                "best_reps_delta": int(stats.get("best_reps") or 0)
                - int(found.get("best_reps") or 0),
                "total_reps": stats.get("total_reps"),
                "previous_total_reps": found.get("total_reps"),
                "total_reps_delta": int(stats.get("total_reps") or 0)
                - int(found.get("total_reps") or 0),
            }
        )

    return {
        "previous_session_id": previous_session.get("session_id") if previous_session else None,
        "previous_session_date": previous_session.get("date") if previous_session else None,
        "tonnage_delta_kg": tonnage_delta,
        "tonnage_delta_percent": tonnage_percent,
        "total_sets_delta": (
            int(current.get("total_sets") or 0) - int(previous_session.get("total_sets") or 0)
            if previous_session
            else None
        ),
        "total_reps_delta": (
            int(current.get("total_reps") or 0) - int(previous_session.get("total_reps") or 0)
            if previous_session
            else None
        ),
        "exercises": comparisons,
    }


def _fmt(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        text = f"{float(value):.2f}".rstrip("0").rstrip(".")
        return text if text not in {"", "-0"} else "0"
    return str(value)


def format_ai_report(summary: dict, comparison: dict | None = None) -> str:
    """Render ready-made markdown tables for the AI coach prompt.

    Everything the coach needs is pre-calculated here: the prompt never
    asks the model to do arithmetic over raw sets.
    """
    recovery = summary.get("recovery", {})
    lines = [
        f"Дата тренировки: {summary.get('date')}",
        f"Длительность (сек): {_fmt(recovery.get('duration_seconds'))}",
        f"Вес тела (кг): {_fmt(recovery.get('body_weight_kg'))}",
        f"Сон (часы): {_fmt(recovery.get('sleep_hours'))}",
        f"Качество сна (1-5): {_fmt(recovery.get('sleep_quality'))}",
        f"Заметки о самочувствии: {recovery.get('notes') or '—'}",
        "",
        "Подходы по упражнениям:",
        "| Упражнение | Подходы | Повторы всего | Тоннаж (кг) | Макс. вес (кг) | "
        "Доп. вес макс. (кг) | Ср. RIR |",
        "|---|---|---|---|---|---|---|",
    ]
    for stats in summary.get("exercises", []):
        lines.append(
            f"| {stats['name']} | {stats['sets_count']} | {stats['total_reps']} | "
            f"{_fmt(stats.get('tonnage_kg'))} | {_fmt(stats.get('max_effective_weight_kg'))} | "
            f"{_fmt(stats.get('max_added_weight_kg'))} | {_fmt(stats.get('avg_rir'))} |"
        )
    if not summary.get("tonnage_complete"):
        lines.append(
            "Примечание: тоннаж посчитан частично — по части подходов нет веса тела, "
            "для них указан только доп. вес."
        )

    lines.extend(
        [
            "",
            "Рабочие подходы по мышечным группам:",
            "| Группа | Подходы |",
            "|---|---|",
        ]
    )
    for group in MUSCLE_GROUPS:
        lines.append(f"| {group} | {summary['sets_by_muscle_group'].get(group, 0)} |")

    pull_push = summary.get("pull_push", {})
    ratio = pull_push.get("ratio")
    lines.extend(
        [
            "",
            f"Средний RIR: {_fmt(summary.get('avg_rir'))} "
            f"(подходов с RIR: {summary.get('rir_sets_count', 0)})",
            f"Pull:Push — тяги: {pull_push.get('pull_sets', 0)}, "
            f"жимы: {pull_push.get('push_sets', 0)}, "
            f"соотношение pull/push: {_fmt(ratio)}",
        ]
    )
    if pull_push.get("imbalance"):
        lines.append(f"Дисбаланс: {pull_push.get('imbalance_reason')}")
    else:
        lines.append("Дисбаланса pull/push не видно.")

    if comparison is not None:
        lines.extend(
            [
                "",
                f"Сравнение с предыдущей сессией "
                f"({comparison.get('previous_session_date') or 'нет данных'}):",
                f"Дельта тоннажа (кг): {_fmt(comparison.get('tonnage_delta_kg'))}, "
                f"дельта подходов: {_fmt(comparison.get('total_sets_delta'))}, "
                f"дельта повторов: {_fmt(comparison.get('total_reps_delta'))}",
                "| Упражнение | Статус | Тоннаж (кг) | Дельта тоннажа (кг) | "
                "Макс. вес (кг) | Дельта веса (кг) | Дельта макс. повторов |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for item in comparison.get("exercises", []):
            lines.append(
                f"| {item['name']} | {item['status']} | {_fmt(item.get('tonnage_kg'))} | "
                f"{_fmt(item.get('tonnage_delta_kg'))} | {_fmt(item.get('max_weight_kg'))} | "
                f"{_fmt(item.get('max_weight_delta_kg'))} | "
                f"{_fmt(item.get('best_reps_delta'))} |"
            )
    return "\n".join(lines)
