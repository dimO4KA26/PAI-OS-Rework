import { describe, expect, it } from 'vitest'
import type { TaskOut } from '../api/types'
import { filterTasksByTab, isTaskOverdue, PLAN_TABS } from '../lib/plan'

const WINTER_NOW = new Date('2026-12-23T23:00:00Z') // 2026-12-24 01:00 Europe/Chisinau (UTC+2)
const SUMMER_NOW = new Date('2026-06-30T22:00:00Z') // 2026-07-01 01:00 Europe/Chisinau (UTC+3)

function makeTask(overrides: Partial<TaskOut>): TaskOut {
  return {
    id: 1,
    title: 'Задача',
    description: null,
    status: 'active',
    due_at: null,
    due_source: 'manual',
    completed_at: null,
    entry_id: null,
    created_at: '2026-12-20T10:00:00Z',
    updated_at: '2026-12-20T10:00:00Z',
    ...overrides,
  }
}

describe('Plan tabs metadata', () => {
  it('exposes the 4 required Plan tabs in order', () => {
    expect(PLAN_TABS.map((t) => [t.id, t.label])).toEqual([
      ['active', 'Активные'],
      ['someday', 'Потом'],
      ['done', 'Готово'],
      ['overdue', 'Срок'],
    ])
  })
})

describe('filterTasksByTab', () => {
  const tasks: TaskOut[] = [
    makeTask({
      id: 1,
      title: 'Старая активная',
      status: 'active',
      due_at: '2026-12-25T10:00:00Z',
      created_at: '2026-12-21T10:00:00Z',
    }),
    makeTask({
      id: 2,
      title: 'Новая активная',
      status: 'active',
      due_at: '2026-12-24T10:00:00Z', // 12:00 Chisinau today (not overdue)
      created_at: '2026-12-23T10:00:00Z',
    }),
    makeTask({
      id: 3,
      title: 'Почитать позже',
      status: 'active',
      due_at: null,
      created_at: '2026-12-22T12:00:00Z',
    }),
    makeTask({
      id: 4,
      title: 'Просроченная вчера',
      status: 'active',
      due_at: '2026-12-23T21:59:00Z', // 23:59 Chisinau Dec 23 -> strictly < midnight Dec 24
      created_at: '2026-12-22T08:00:00Z',
    }),
    makeTask({
      id: 5,
      title: 'Ровно полночь сегодня',
      status: 'active',
      due_at: '2026-12-23T22:00:00Z', // 00:00 Chisinau Dec 24 -> NOT overdue
      created_at: '2026-12-22T09:00:00Z',
    }),
    makeTask({
      id: 6,
      title: 'Готовая 1',
      status: 'done',
      due_at: '2026-12-22T12:00:00Z',
      completed_at: '2026-12-23T10:00:00Z',
      created_at: '2026-12-20T10:00:00Z',
    }),
    makeTask({
      id: 7,
      title: 'Готовая 2 (позже)',
      status: 'done',
      due_at: null,
      completed_at: '2026-12-23T20:00:00Z',
      created_at: '2026-12-20T11:00:00Z',
    }),
  ]

  it('filters active tab: not done, due_at != null, sorted created_at DESC', () => {
    const result = filterTasksByTab(tasks, 'active', WINTER_NOW)
    expect(result.map((t) => t.id)).toEqual([2, 5, 4, 1])
  })

  it('filters someday tab («Потом»): due_at === null only, never overdue', () => {
    const result = filterTasksByTab(tasks, 'someday', WINTER_NOW)
    expect(result.map((t) => t.id)).toEqual([3])
    expect(isTaskOverdue(result[0], WINTER_NOW)).toBe(false)
  })

  it('filters done tab («Готово»): status === done, sorted completed_at DESC', () => {
    const result = filterTasksByTab(tasks, 'done', WINTER_NOW)
    expect(result.map((t) => t.id)).toEqual([7, 6])
  })

  it('filters overdue tab («Срок») strictly before Europe/Chisinau day start (winter UTC+2)', () => {
    const result = filterTasksByTab(tasks, 'overdue', WINTER_NOW)
    // Task 4 (21:59Z Dec 23) is overdue; Task 5 (22:00Z Dec 23 = 00:00 Chisinau Dec 24) is NOT
    expect(result.map((t) => t.id)).toEqual([4])
  })

  it('respects summer DST boundary (Europe/Chisinau UTC+3)', () => {
    const summerTasks: TaskOut[] = [
      makeTask({ id: 10, title: 'До полуночи', due_at: '2026-06-30T20:59:59Z' }),
      makeTask({ id: 11, title: 'Полночь 1 июля', due_at: '2026-06-30T21:00:00Z' }),
    ]
    const overdue = filterTasksByTab(summerTasks, 'overdue', SUMMER_NOW)
    expect(overdue.map((t) => t.id)).toEqual([10])
  })
})
