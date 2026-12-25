import type { HabitCalendarDay, WorkoutSessionOut } from '../api/types'
import { addCalendarDaysIso } from './time'

export interface DayProgress {
  done: number
  total: number
  percent: number
  ratio: number
}

export interface HabitLike {
  done_today: boolean
}

function toNonNegativeInt(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 0
  return Math.floor(value)
}

export function calculateDayProgress(doneInput: number, totalInput: number): DayProgress {
  const total = toNonNegativeInt(totalInput)
  const rawDone = toNonNegativeInt(doneInput)
  const done = total > 0 ? Math.min(rawDone, total) : 0
  if (total === 0) {
    return { done: 0, total: 0, percent: 0, ratio: 0 }
  }
  const ratio = done / total
  const percent = Math.round(ratio * 100)
  return { done, total, percent, ratio }
}

export function calculateHabitProgress(habits: ReadonlyArray<HabitLike>): {
  done: number
  total: number
  percent: number
} {
  const total = habits.length
  const done = habits.reduce((acc, habit) => acc + (habit.done_today ? 1 : 0), 0)
  const percent = total === 0 ? 0 : Math.round((done / total) * 100)
  return { done, total, percent }
}

export function pluralizeTasksRu(count: number): string {
  const abs = Math.abs(Math.floor(count))
  const mod100 = abs % 100
  const mod10 = abs % 10
  if (mod100 >= 11 && mod100 <= 19) return 'задач'
  if (mod10 === 1) return 'задача'
  if (mod10 >= 2 && mod10 <= 4) return 'задачи'
  return 'задач'
}

export function formatDoneOfTasksRu(done: number, total: number): string {
  return `${done} из ${total} ${pluralizeTasksRu(total)}`
}

export interface HabitStreakResult {
  days: number
  /** True when the loaded calendar ends in the middle of a possible longer streak. */
  truncated: boolean
}

function isCompleteDay(day: HabitCalendarDay | undefined): boolean {
  return Boolean(day && day.total > 0 && day.completed >= day.total)
}

/**
 * Calculates a streak only from days returned by /habits/calendar. If today is
 * not complete yet, yesterday is used so the current streak is not erased
 * before the day ends. The previous month can be supplied to cross a boundary.
 */
export function calculateHabitStreak(
  days: ReadonlyArray<HabitCalendarDay>,
  today: string,
): HabitStreakResult {
  const validDays = days.filter((day) => /^\d{4}-\d{2}-\d{2}$/.test(day.date))
  if (validDays.length === 0) return { days: 0, truncated: false }
  const byDate = new Map(validDays.map((day) => [day.date, day]))
  const earliest = validDays.map((day) => day.date).sort()[0]
  let cursor = isCompleteDay(byDate.get(today)) ? today : addCalendarDaysIso(today, -1)
  let count = 0
  let truncated = false

  // A finite guard protects against malformed API data without inventing days.
  while (count < 3660) {
    const day = byDate.get(cursor)
    if (!isCompleteDay(day)) break
    count += 1
    if (cursor === earliest) {
      truncated = true
      break
    }
    cursor = addCalendarDaysIso(cursor, -1)
  }
  return { days: count, truncated }
}

export interface HeatmapCell {
  date: string
  completed: number | null
  total: number | null
  percent: number | null
  hasData: boolean
}

/** Maps real calendar rows to a fixed window; missing API days stay explicitly empty. */
export function mapHeatmapDays(
  days: ReadonlyArray<HabitCalendarDay>,
  endDate: string,
  count = 14,
): HeatmapCell[] {
  const byDate = new Map(days.map((day) => [day.date, day]))
  return Array.from({ length: Math.max(0, count) }, (_, index) => {
    const date = addCalendarDaysIso(endDate, index - Math.max(0, count) + 1)
    const day = byDate.get(date)
    return {
      date,
      completed: day?.completed ?? null,
      total: day?.total ?? null,
      percent: day?.percent ?? null,
      hasData: Boolean(day),
    }
  })
}

export function getLatestWorkout(
  sessions: ReadonlyArray<WorkoutSessionOut>,
): WorkoutSessionOut | null {
  if (sessions.length === 0) return null
  return [...sessions].sort((a, b) => {
    const byDate = b.date.localeCompare(a.date)
    return byDate !== 0 ? byDate : b.id - a.id
  })[0]
}
