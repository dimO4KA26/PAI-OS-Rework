"""Регрессионные тесты для screen time (Уровень 5).

Каждый найденный баг сохраняется как тест, чтобы бот не ломался
при очередном вайбкодинге. Перед любым слиянием в main прогоняем: pytest tests/.

Баг: когда нет данных screen time, сервис не должен падать — должен
вернуть пустую структуру с total_seconds == 0.
"""

from __future__ import annotations

from collections import namedtuple

from app.services.screen_time import ScreenTimeService

# Минимальный мок ScreenTimeReport с нужными атрибутами.
_Report = namedtuple("_Report", ["reported_total_seconds", "apps_json"])


def _calc_week_stats_with(session: object, snapshots: list) -> dict:
    """Обёртка над ScreenTimeService._calc_week_stats без БД."""
    return ScreenTimeService(session)._calc_week_stats(snapshots, "2026-12-21")


def test_screentime_week_stats_empty_data():
    """Баг: пустой список снимков не должен приводить к 500 ошибке.

    Ожидаем: total_seconds == 0, days_with_data == 0, top_apps == [].
    """
    result = _calc_week_stats_with(None, [])
    assert result["total_seconds"] == 0
    assert result["total_minutes"] == 0
    assert result["days_with_data"] == 0
    assert result["avg_daily_seconds"] == 0
    assert result["top_apps"] == []


def test_screentime_week_stats_with_data():
    """Ненулевые данные считаются корректно."""
    reports = [
        _Report(reported_total_seconds=3600, apps_json=[{"name": "ChatGPT", "duration_seconds": 1800}]),
        _Report(reported_total_seconds=1800, apps_json=[{"name": "Telegram", "duration_seconds": 1800}]),
    ]
    result = _calc_week_stats_with(None, reports)
    assert result["total_seconds"] == 5400
    assert result["days_with_data"] == 2
    assert result["top_apps"][0]["name"] == "ChatGPT"


def test_empty_weekly_comparison_structure():
    """Структура пустой еженедельной сравнительной выборки."""
    service = ScreenTimeService(None)
    result = service._empty_weekly_comparison()
    assert result["current_week"]["total_seconds"] == 0
    assert result["previous_week"]["total_seconds"] == 0
    assert result["change_pct"] is None
