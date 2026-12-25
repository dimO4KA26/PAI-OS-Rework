import { describe, expect, it } from 'vitest'
import {
  calculateDayProgress,
  calculateHabitProgress,
  calculateHabitStreak,
  formatDoneOfTasksRu,
  getLatestWorkout,
  mapHeatmapDays,
  pluralizeTasksRu,
} from '../lib/progress'
import type { HabitCalendarDay, WorkoutSessionOut } from '../api/types'

describe('calculateDayProgress', () => {
  it('returns zero when there are no tasks', () => {
    expect(calculateDayProgress(0, 0)).toEqual({
      done: 0,
      total: 0,
      percent: 0,
      ratio: 0,
    })
  })

  it('computes exact percentage and ratio for partial completion', () => {
    expect(calculateDayProgress(2, 5)).toEqual({
      done: 2,
      total: 5,
      percent: 40,
      ratio: 0.4,
    })
  })

  it('handles 100% completion and clamps out-of-range inputs', () => {
    expect(calculateDayProgress(5, 5)).toEqual({
      done: 5,
      total: 5,
      percent: 100,
      ratio: 1,
    })
    expect(calculateDayProgress(9, 4)).toEqual({
      done: 4,
      total: 4,
      percent: 100,
      ratio: 1,
    })
    expect(calculateDayProgress(-3, 0)).toEqual({
      done: 0,
      total: 0,
      percent: 0,
      ratio: 0,
    })
    expect(calculateDayProgress(Number.NaN, Number.POSITIVE_INFINITY)).toEqual({
      done: 0,
      total: 0,
      percent: 0,
      ratio: 0,
    })
  })
})

describe('calculateHabitProgress', () => {
  it('counts completed habits and handles empty list', () => {
    expect(calculateHabitProgress([])).toEqual({ done: 0, total: 0, percent: 0 })
    expect(
      calculateHabitProgress([
        { done_today: true },
        { done_today: false },
        { done_today: true },
        { done_today: true },
      ]),
    ).toEqual({ done: 3, total: 4, percent: 75 })
  })
})

describe('Russian task count formatting', () => {
  it('pluralizes Russian task nouns correctly', () => {
    expect(pluralizeTasksRu(0)).toBe('задач')
    expect(pluralizeTasksRu(1)).toBe('задача')
    expect(pluralizeTasksRu(2)).toBe('задачи')
    expect(pluralizeTasksRu(4)).toBe('задачи')
    expect(pluralizeTasksRu(5)).toBe('задач')
    expect(pluralizeTasksRu(11)).toBe('задач')
    expect(pluralizeTasksRu(21)).toBe('задача')
    expect(formatDoneOfTasksRu(1, 1)).toBe('1 из 1 задача')
    expect(formatDoneOfTasksRu(2, 3)).toBe('2 из 3 задачи')
    expect(formatDoneOfTasksRu(0, 5)).toBe('0 из 5 задач')
  })
})

describe('habit calendar helpers', () => {
  const day = (date: string, completed: number, total = 2): HabitCalendarDay => ({
    date,
    completed,
    total,
    percent: total ? Math.round((completed / total) * 100) : 0,
  })

  it('counts a current streak and keeps yesterday when today is not done', () => {
    const days = [
      day('2026-12-22', 0),
      day('2026-12-23', 2),
      day('2026-12-24', 2),
      day('2026-12-25', 1),
    ]
    expect(calculateHabitStreak(days, '2026-12-25')).toEqual({ days: 2, truncated: false })
    expect(calculateHabitStreak(days, '2026-12-26')).toEqual({ days: 0, truncated: false })
  })

  it('marks a streak that reaches the beginning of loaded history', () => {
    const days = [day('2026-12-24', 2), day('2026-12-25', 2)]
    expect(calculateHabitStreak(days, '2026-12-25')).toEqual({ days: 2, truncated: true })
  })

  it('maps 14 real days and leaves missing days empty', () => {
    const cells = mapHeatmapDays([day('2026-12-25', 2)], '2026-12-25')
    expect(cells).toHaveLength(14)
    expect(cells[13]).toMatchObject({ date: '2026-12-25', hasData: true, percent: 100 })
    expect(cells[12]).toMatchObject({ date: '2026-12-24', hasData: false, percent: null })
  })

  it('selects the latest real workout by date and id', () => {
    const sessions = [
      { id: 1, date: '2026-12-20' },
      { id: 3, date: '2026-12-25' },
      { id: 2, date: '2026-12-25' },
    ] as WorkoutSessionOut[]
    expect(getLatestWorkout(sessions)?.id).toBe(3)
    expect(getLatestWorkout([])).toBeNull()
  })
})
