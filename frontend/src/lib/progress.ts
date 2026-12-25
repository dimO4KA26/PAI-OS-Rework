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
