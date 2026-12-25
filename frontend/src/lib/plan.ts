import type { TaskOut, TaskTab } from '../api/types'
import { APP_TIMEZONE, localDateIsoInTimeZone, localDayStartUtcMs } from './time'

export interface PlanTabMeta {
  id: TaskTab
  label: string
  subtitle: string
  emptyTitle: string
  emptyDescription: string
}

/**
 * 4 Plan tabs aligned 1-to-1 with backend GET /api/v1/tasks?tab=...
 * - «Активные» -> active (due_at IS NOT NULL, status != done, created_at DESC)
 * - «Потом»    -> someday («Чем заняться», due_at IS NULL, status != done, created_at DESC)
 * - «Готово»   -> done (status == done, completed_at DESC)
 * - «Срок»     -> overdue (due_at < start of today Europe/Chisinau, status != done)
 */
export const PLAN_TABS: readonly PlanTabMeta[] = [
  {
    id: 'active',
    label: 'Активные',
    subtitle: 'Задачи со сроком, новые сверху',
    emptyTitle: 'Активных задач со сроком нет',
    emptyDescription: 'Добавьте задачу с датой или перенесите сюда задачу из «Потом».',
  },
  {
    id: 'someday',
    label: 'Потом',
    subtitle: 'Без дедлайна («Чем заняться»)',
    emptyTitle: 'В «Потом» пока пусто',
    emptyDescription: 'Добавьте задачи «почитать позже» или «сделать когда-нибудь» без срока.',
  },
  {
    id: 'done',
    label: 'Готово',
    subtitle: 'Завершённые задачи',
    emptyTitle: 'Выполненных задач пока нет',
    emptyDescription: 'Отмеченные задачи появятся здесь — при желании их можно вернуть.',
  },
  {
    id: 'overdue',
    label: 'Срок',
    subtitle: 'Просрочено до сегодняшнего дня',
    emptyTitle: 'Просроченных задач нет',
    emptyDescription: 'Все задачи с прошедшим дедлайном закрыты или перенесены.',
  },
] as const

export function getPlanTabMeta(tab: TaskTab): PlanTabMeta {
  return PLAN_TABS.find((item) => item.id === tab) ?? PLAN_TABS[0]
}

export function isTaskOverdue(
  task: Pick<TaskOut, 'status' | 'due_at'>,
  now: Date = new Date(),
  timeZone: string = APP_TIMEZONE,
): boolean {
  if (task.status === 'done' || !task.due_at) return false
  const dueMs = new Date(task.due_at).getTime()
  if (Number.isNaN(dueMs)) return false
  const todayIso = localDateIsoInTimeZone(now, timeZone)
  const dayStartMs = localDayStartUtcMs(todayIso, timeZone)
  return dueMs < dayStartMs
}

export function matchesPlanTab(
  task: Pick<TaskOut, 'status' | 'due_at'>,
  tab: TaskTab,
  now: Date = new Date(),
  timeZone: string = APP_TIMEZONE,
): boolean {
  const isDone = task.status === 'done'
  switch (tab) {
    case 'active':
      return !isDone && task.due_at !== null
    case 'someday':
      return !isDone && task.due_at === null
    case 'done':
      return isDone
    case 'overdue':
      return isTaskOverdue(task, now, timeZone)
    default:
      return false
  }
}

function parseTimestamp(iso: string | null | undefined): number {
  if (!iso) return 0
  const ms = new Date(iso).getTime()
  return Number.isNaN(ms) ? 0 : ms
}

export function filterTasksByTab<T extends TaskOut>(
  tasks: ReadonlyArray<T>,
  tab: TaskTab,
  now: Date = new Date(),
  timeZone: string = APP_TIMEZONE,
): T[] {
  const filtered = tasks.filter((task) => matchesPlanTab(task, tab, now, timeZone))

  return filtered.sort((a, b) => {
    if (tab === 'overdue') {
      const dueDiff = parseTimestamp(a.due_at) - parseTimestamp(b.due_at)
      if (dueDiff !== 0) return dueDiff
      const createdDiff = parseTimestamp(b.created_at) - parseTimestamp(a.created_at)
      if (createdDiff !== 0) return createdDiff
      return b.id - a.id
    }
    if (tab === 'done') {
      const doneDiff = parseTimestamp(b.completed_at) - parseTimestamp(a.completed_at)
      if (doneDiff !== 0) return doneDiff
      const createdDiff = parseTimestamp(b.created_at) - parseTimestamp(a.created_at)
      if (createdDiff !== 0) return createdDiff
      return b.id - a.id
    }
    // active & someday: strictly created_at DESC, id DESC
    const createdDiff = parseTimestamp(b.created_at) - parseTimestamp(a.created_at)
    if (createdDiff !== 0) return createdDiff
    return b.id - a.id
  })
}
