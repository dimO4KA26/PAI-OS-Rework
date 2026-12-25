import { describe, expect, it } from 'vitest'
import {
  buildQuickDueIso,
  formatTaskDueBadge,
  formatTimeRu,
  formatTodayHeadingRu,
  localDateIsoInTimeZone,
  previousMonthIso,
} from '../lib/time'

describe('Europe/Chisinau time formatting', () => {
  it('formats weekday and date in Russian in Europe/Chisinau', () => {
    // 2026-12-25T08:00:00Z is Friday 10:00 in Chisinau (UTC+2)
    const winter = formatTodayHeadingRu('2026-12-25')
    expect(winter.weekday).toBe('Пятница')
    expect(winter.dayMonth).toBe('25 декабря')
    expect(winter.full).toBe('Пятница, 25 декабря')

    // Summer UTC+3: 2026-07-01T22:30:00Z is already 2026-07-02 01:30 in Chisinau
    const summerInstant = new Date('2026-07-01T22:30:00Z')
    expect(localDateIsoInTimeZone(summerInstant)).toBe('2026-07-02')
    expect(formatTimeRu('2026-07-01T22:30:00Z')).toBe('01:30')
  })

  it('formats HH:MM in winter Europe/Chisinau', () => {
    expect(formatTimeRu('2026-12-25T14:30:00Z')).toBe('16:30')
    expect(formatTimeRu(null)).toBe('')
    expect(formatTimeRu('not-a-date')).toBe('')
  })

  it('classifies due badges for today, tomorrow, yesterday (overdue), and someday', () => {
    const now = new Date('2026-12-25T09:00:00Z') // 11:00 Chisinau

    expect(formatTaskDueBadge('2026-12-25T15:00:00Z', now)).toMatchObject({
      label: 'Сегодня, 17:00',
      timeLabel: '17:00',
      isOverdue: false,
      isToday: true,
    })

    expect(formatTaskDueBadge('2026-12-26T07:00:00Z', now)).toMatchObject({
      label: 'Завтра, 09:00',
      isOverdue: false,
      isToday: false,
    })

    expect(formatTaskDueBadge('2026-12-24T12:00:00Z', now)).toMatchObject({
      label: 'Вчера, 14:00',
      isOverdue: true,
      isToday: false,
    })

    expect(formatTaskDueBadge(null, now)).toEqual({
      label: 'Без срока',
      timeLabel: '',
      isOverdue: false,
      isToday: false,
    })
  })

  it('builds exact UTC ISO strings from Europe/Chisinau quick due presets', () => {
    const winterNow = new Date('2026-12-25T09:00:00Z') // Dec 25 11:00 Chisinau (UTC+2)
    expect(buildQuickDueIso('none', winterNow)).toBeNull()
    // 18:00 Chisinau = 16:00Z in winter
    expect(buildQuickDueIso('today', winterNow)).toBe('2026-12-25T16:00:00.000Z')
    // Tomorrow Dec 26 10:00 Chisinau = 08:00Z
    expect(buildQuickDueIso('tomorrow', winterNow)).toBe('2026-12-26T08:00:00.000Z')
    // +7 days Jan 1 2027 10:00 Chisinau = 08:00Z
    expect(buildQuickDueIso('plus7', winterNow)).toBe('2027-01-01T08:00:00.000Z')
    // Custom date
    expect(buildQuickDueIso('date:2026-12-31', winterNow)).toBe('2026-12-31T08:00:00.000Z')
  })
})

describe('previousMonthIso', () => {
  it.each([
    ['2026-12-25', '2026-11'],
    ['2026-12-01', '2026-11'],
    ['2026-01-15', '2025-12'],
  ])('returns the previous month for %s', (date, expected) => {
    expect(previousMonthIso(date)).toBe(expected)
  })
})
