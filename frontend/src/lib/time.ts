export const APP_TIMEZONE = 'Europe/Chisinau'

interface ZonedParts {
  year: number
  month: number
  day: number
  hour: number
  minute: number
  second: number
}

function getZonedParts(date: Date, timeZone: string): ZonedParts {
  const dtf = new Intl.DateTimeFormat('en-GB', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  })
  const parts = dtf.formatToParts(date)
  const map: Record<string, number> = {}
  for (const part of parts) {
    if (part.type !== 'literal') {
      map[part.type] = Number(part.value)
    }
  }
  return {
    year: map.year,
    month: map.month,
    day: map.day,
    hour: map.hour === 24 ? 0 : map.hour,
    minute: map.minute,
    second: map.second,
  }
}

/**
 * Converts a wall-clock date/time in a specific IANA timezone (e.g. Europe/Chisinau)
 * into an exact UTC Date, handling winter UTC+2 and summer UTC+3 DST accurately.
 */
export function zonedWallTimeToUtcDate(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
  timeZone: string = APP_TIMEZONE,
): Date {
  const targetWallMs = Date.UTC(year, month - 1, day, hour, minute, 0, 0)
  let guessUtcMs = targetWallMs
  // Two-pass offset convergence handles DST transitions cleanly
  for (let i = 0; i < 2; i += 1) {
    const rendered = getZonedParts(new Date(guessUtcMs), timeZone)
    const renderedWallMs = Date.UTC(
      rendered.year,
      rendered.month - 1,
      rendered.day,
      rendered.hour,
      rendered.minute,
      rendered.second,
      0,
    )
    const diff = renderedWallMs - targetWallMs
    if (diff === 0) break
    guessUtcMs -= diff
  }
  return new Date(guessUtcMs)
}

export function localDateIsoInTimeZone(
  date: Date = new Date(),
  timeZone: string = APP_TIMEZONE,
): string {
  const { year, month, day } = getZonedParts(date, timeZone)
  return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}

export function addCalendarDaysIso(dateIso: string, days: number): string {
  const [y, m, d] = dateIso.split('-').map(Number)
  const utc = new Date(Date.UTC(y, m - 1, d + days))
  return `${String(utc.getUTCFullYear()).padStart(4, '0')}-${String(utc.getUTCMonth() + 1).padStart(2, '0')}-${String(utc.getUTCDate()).padStart(2, '0')}`
}

/** Returns the previous calendar month as YYYY-MM for a date or month input. */
export function previousMonthIso(dateOrMonth: string): string {
  const currentMonth = dateOrMonth.slice(0, 7)
  return addCalendarDaysIso(`${currentMonth}-01`, -1).slice(0, 7)
}

export function localDayStartUtcMs(
  dateIso: string,
  timeZone: string = APP_TIMEZONE,
): number {
  const [y, m, d] = dateIso.split('-').map(Number)
  return zonedWallTimeToUtcDate(y, m, d, 0, 0, timeZone).getTime()
}

const RU_MONTHS_GENITIVE = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
] as const

export function formatTodayHeadingRu(
  input: Date | string = new Date(),
  timeZone: string = APP_TIMEZONE,
): { weekday: string; dayMonth: string; full: string; dateIso: string } {
  let dateObj: Date
  let dateIso: string

  if (typeof input === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(input)) {
    const [y, m, d] = input.split('-').map(Number)
    dateObj = zonedWallTimeToUtcDate(y, m, d, 12, 0, timeZone)
    dateIso = input
  } else {
    dateObj = typeof input === 'string' ? new Date(input) : input
    if (Number.isNaN(dateObj.getTime())) {
      dateObj = new Date()
    }
    dateIso = localDateIsoInTimeZone(dateObj, timeZone)
  }

  const parts = getZonedParts(dateObj, timeZone)
  const weekdayRaw = new Intl.DateTimeFormat('ru-RU', {
    timeZone,
    weekday: 'long',
  }).format(dateObj)
  const weekday = weekdayRaw ? weekdayRaw[0].toUpperCase() + weekdayRaw.slice(1) : ''
  const monthName = RU_MONTHS_GENITIVE[parts.month - 1] ?? ''
  const dayMonth = `${parts.day} ${monthName}`

  return {
    weekday,
    dayMonth,
    full: `${weekday}, ${dayMonth}`,
    dateIso,
  }
}

export function formatTimeRu(
  iso: string | null | undefined,
  timeZone: string = APP_TIMEZONE,
): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const { hour, minute } = getZonedParts(date, timeZone)
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`
}

export function formatDateShortRu(
  iso: string | null | undefined,
  timeZone: string = APP_TIMEZONE,
): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const { day, month } = getZonedParts(date, timeZone)
  const shortMonths = [
    'янв',
    'фев',
    'мар',
    'апр',
    'мая',
    'июн',
    'июл',
    'авг',
    'сен',
    'окт',
    'ноя',
    'дек',
  ]
  return `${day} ${shortMonths[month - 1] ?? ''}`
}

export interface TaskDueDisplay {
  label: string
  timeLabel: string
  isOverdue: boolean
  isToday: boolean
}

export function formatTaskDueBadge(
  dueAt: string | null | undefined,
  now: Date = new Date(),
  timeZone: string = APP_TIMEZONE,
): TaskDueDisplay {
  if (!dueAt) {
    return { label: 'Без срока', timeLabel: '', isOverdue: false, isToday: false }
  }
  const dueDate = new Date(dueAt)
  if (Number.isNaN(dueDate.getTime())) {
    return { label: '', timeLabel: '', isOverdue: false, isToday: false }
  }

  const todayIso = localDateIsoInTimeZone(now, timeZone)
  const tomorrowIso = addCalendarDaysIso(todayIso, 1)
  const yesterdayIso = addCalendarDaysIso(todayIso, -1)
  const dueIso = localDateIsoInTimeZone(dueDate, timeZone)
  const timeLabel = formatTimeRu(dueAt, timeZone)
  const dayStartMs = localDayStartUtcMs(todayIso, timeZone)
  const isOverdue = dueDate.getTime() < dayStartMs

  if (dueIso === todayIso) {
    return { label: `Сегодня, ${timeLabel}`, timeLabel, isOverdue: false, isToday: true }
  }
  if (dueIso === tomorrowIso) {
    return { label: `Завтра, ${timeLabel}`, timeLabel, isOverdue: false, isToday: false }
  }
  if (dueIso === yesterdayIso) {
    return { label: `Вчера, ${timeLabel}`, timeLabel, isOverdue: true, isToday: false }
  }
  const dateShort = formatDateShortRu(dueAt, timeZone)
  return {
    label: `${dateShort}, ${timeLabel}`,
    timeLabel,
    isOverdue,
    isToday: false,
  }
}

export type QuickDuePreset = 'none' | 'today' | 'tomorrow' | 'plus7' | `date:${string}`

export function buildQuickDueIso(
  preset: QuickDuePreset,
  now: Date = new Date(),
  timeZone: string = APP_TIMEZONE,
): string | null {
  if (preset === 'none') return null
  const todayIso = localDateIsoInTimeZone(now, timeZone)

  if (preset === 'today') {
    const [y, m, d] = todayIso.split('-').map(Number)
    return zonedWallTimeToUtcDate(y, m, d, 18, 0, timeZone).toISOString()
  }
  if (preset === 'tomorrow') {
    const tomorrowIso = addCalendarDaysIso(todayIso, 1)
    const [y, m, d] = tomorrowIso.split('-').map(Number)
    return zonedWallTimeToUtcDate(y, m, d, 10, 0, timeZone).toISOString()
  }
  if (preset === 'plus7') {
    const nextWeekIso = addCalendarDaysIso(todayIso, 7)
    const [y, m, d] = nextWeekIso.split('-').map(Number)
    return zonedWallTimeToUtcDate(y, m, d, 10, 0, timeZone).toISOString()
  }
  if (preset.startsWith('date:')) {
    const rawDate = preset.slice(5).trim()
    if (!/^\d{4}-\d{2}-\d{2}$/.test(rawDate)) return null
    const [y, m, d] = rawDate.split('-').map(Number)
    return zonedWallTimeToUtcDate(y, m, d, 10, 0, timeZone).toISOString()
  }
  return null
}
