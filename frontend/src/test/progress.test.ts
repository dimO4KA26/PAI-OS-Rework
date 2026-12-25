import { describe, expect, it } from 'vitest'
import {
  calculateDayProgress,
  calculateHabitProgress,
  formatDoneOfTasksRu,
  pluralizeTasksRu,
} from '../lib/progress'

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
