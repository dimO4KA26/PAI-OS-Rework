import type {
  ScreenTimeAppItem,
  ScreenTimeDailyDay,
  ScreenTimeDeviceBreakdown,
} from '../api/types'
import { addCalendarDaysIso } from './time'

export interface CategoryStyle {
  key: string
  label: string
  color: string
}

export interface CategorySlice {
  category: string
  label: string
  color: string
  seconds: number
  percent: number
}

export interface RingArcGeometry {
  category: string
  label: string
  color: string
  seconds: number
  percent: number
  startAngle: number
  endAngle: number
  midAngle: number
  sweepAngle: number
  pathD: string
  arcLength: number
  isFullCircle: boolean
  popOffsetX: number
  popOffsetY: number
}

export interface DeviceSplit {
  pcSeconds: number
  iphoneSeconds: number
  otherSeconds: number
  hasPc: boolean
  hasIphone: boolean
}

const CATEGORY_STYLES: Record<string, CategoryStyle> = {
  ai: { key: 'ai', label: 'ИИ', color: '#34D399' },
  work: { key: 'work', label: 'Работа', color: '#60A5FA' },
  productivity: { key: 'productivity', label: 'Дела', color: '#38BDF8' },
  communication: { key: 'communication', label: 'Общение', color: '#A78BFA' },
  social: { key: 'social', label: 'Соцсети', color: '#F472B6' },
  video: { key: 'video', label: 'Видео', color: '#FBBF24' },
  games: { key: 'games', label: 'Игры', color: '#FB7185' },
  internet: { key: 'internet', label: 'Браузер', color: '#2DD4BF' },
  music: { key: 'music', label: 'Музыка', color: '#818CF8' },
  education: { key: 'education', label: 'Учёба', color: '#4ADE80' },
  news: { key: 'news', label: 'Новости', color: '#94A3B8' },
  shopping: { key: 'shopping', label: 'Покупки', color: '#F59E0B' },
  finance: { key: 'finance', label: 'Финансы', color: '#22D3EE' },
  health: { key: 'health', label: 'Здоровье', color: '#10B981' },
  utilities: { key: 'utilities', label: 'Утилиты', color: '#64748B' },
  other: { key: 'other', label: 'Другое', color: '#6B7280' },
  untracked: { key: 'untracked', label: 'Прочее', color: '#4B5563' },
}

export function getCategoryStyle(category: string): CategoryStyle {
  const normalized = (category || 'other').trim().toLowerCase()
  return (
    CATEGORY_STYLES[normalized] ?? {
      key: normalized || 'other',
      label: 'Другое',
      color: '#6B7280',
    }
  )
}

export function formatDurationRu(totalSeconds: number): string {
  if (!Number.isFinite(totalSeconds) || totalSeconds <= 0) return '0м'
  const secs = Math.floor(totalSeconds)
  if (secs < 60) return `${secs}с`
  const totalMinutes = Math.round(secs / 60)
  if (totalMinutes < 60) return `${totalMinutes}м`
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  return minutes === 0 ? `${hours}ч` : `${hours}ч ${minutes}м`
}

/**
 * Groups real backend Screen Time apps by category and computes percentage slices.
 * Never invents apps; optionally records untracked system remainder when reported total exceeds sum of apps.
 */
export function aggregateScreenTimeCategories(
  topApps: ReadonlyArray<ScreenTimeAppItem>,
  reportedTotalSeconds: number,
): CategorySlice[] {
  const totals = new Map<string, number>()
  let sumApps = 0

  for (const app of topApps) {
    const secs = Number.isFinite(app.duration_seconds) ? Math.floor(app.duration_seconds) : 0
    if (secs <= 0) continue
    const key = (app.category || 'other').trim().toLowerCase() || 'other'
    totals.set(key, (totals.get(key) ?? 0) + secs)
    sumApps += secs
  }

  const safeReported = Number.isFinite(reportedTotalSeconds) ? Math.max(0, Math.floor(reportedTotalSeconds)) : 0

  // If reported total is noticeably greater than sum of apps (e.g. iOS total without per-app detail),
  // add an honest remainder slice instead of inventing apps.
  if (safeReported > sumApps && safeReported - sumApps >= 60) {
    totals.set('untracked', (totals.get('untracked') ?? 0) + (safeReported - sumApps))
    sumApps = safeReported
  }

  const denominator = Math.max(sumApps, 0)
  if (denominator <= 0) return []

  const slices: CategorySlice[] = []
  for (const [key, seconds] of totals.entries()) {
    if (seconds <= 0) continue
    const style = getCategoryStyle(key)
    slices.push({
      category: style.key,
      label: style.label,
      color: style.color,
      seconds,
      percent: Math.round((seconds / denominator) * 100),
    })
  }

  slices.sort((a, b) => {
    if (b.seconds !== a.seconds) return b.seconds - a.seconds
    if (a.category === 'untracked') return 1
    if (b.category === 'untracked') return -1
    return a.category.localeCompare(b.category)
  })
  return slices
}

export function polarToCartesian(
  cx: number,
  cy: number,
  radius: number,
  angleDegrees: number,
): { x: number; y: number } {
  const rad = ((angleDegrees - 90) * Math.PI) / 180
  return {
    x: cx + radius * Math.cos(rad),
    y: cy + radius * Math.sin(rad),
  }
}

export function describeArcPath(
  cx: number,
  cy: number,
  radius: number,
  startAngle: number,
  endAngle: number,
): string {
  const start = polarToCartesian(cx, cy, radius, endAngle)
  const end = polarToCartesian(cx, cy, radius, startAngle)
  const largeArcFlag = endAngle - startAngle <= 180 ? '0' : '1'
  return `M ${start.x.toFixed(3)} ${start.y.toFixed(3)} A ${radius} ${radius} 0 ${largeArcFlag} 0 ${end.x.toFixed(3)} ${end.y.toFixed(3)}`
}

export interface ComputeRingArcsOptions {
  cx: number
  cy: number
  radius: number
  gapDegrees?: number
  popDistance?: number
}

/**
 * Pure SVG geometry for a multi-segment donut ring starting at 12 o'clock (-90 deg).
 * Guarantees total angle <= 360 deg, clean gaps between slices, and radial pop-out vectors.
 */
export function computeRingArcs(
  slices: ReadonlyArray<CategorySlice>,
  options: ComputeRingArcsOptions,
): RingArcGeometry[] {
  const { cx, cy, radius, gapDegrees = 4, popDistance = 4.5 } = options
  const positive = slices.filter((s) => s.seconds > 0)
  const totalSeconds = positive.reduce((acc, slice) => acc + slice.seconds, 0)
  if (totalSeconds <= 0) return []

  if (positive.length === 1) {
    const only = positive[0]
    return [
      {
        ...only,
        percent: 100,
        startAngle: 0,
        endAngle: 360,
        midAngle: 180,
        sweepAngle: 360,
        pathD: '',
        arcLength: 2 * Math.PI * radius,
        isFullCircle: true,
        popOffsetX: 0,
        popOffsetY: -popDistance,
      },
    ]
  }

  const effectiveGap = positive.length > 1 ? Math.min(gapDegrees, 8) : 0
  const totalGap = effectiveGap * positive.length
  const availableSweep = Math.max(180, 360 - totalGap)

  let cursor = 0
  return positive.map((slice) => {
    const fraction = slice.seconds / totalSeconds
    const rawSweep = fraction * availableSweep
    const sweepAngle = Math.max(4, rawSweep)
    const startAngle = cursor + effectiveGap / 2
    const endAngle = startAngle + sweepAngle
    cursor += sweepAngle + effectiveGap

    const midAngle = startAngle + sweepAngle / 2
    const midRad = ((midAngle - 90) * Math.PI) / 180
    const isFullCircle = sweepAngle >= 359.5

    return {
      ...slice,
      startAngle,
      endAngle,
      midAngle,
      sweepAngle,
      pathD: isFullCircle ? '' : describeArcPath(cx, cy, radius, startAngle, endAngle),
      arcLength: (sweepAngle / 360) * 2 * Math.PI * radius,
      isFullCircle,
      popOffsetX: Number((Math.cos(midRad) * popDistance).toFixed(3)),
      popOffsetY: Number((Math.sin(midRad) * popDistance).toFixed(3)),
    }
  })
}

export function extractDeviceSplit(
  devices: ReadonlyArray<ScreenTimeDeviceBreakdown>,
): DeviceSplit {
  let pcSeconds = 0
  let iphoneSeconds = 0
  let otherSeconds = 0
  let hasPc = false
  let hasIphone = false

  for (const device of devices) {
    const platform = (device.platform || '').trim().toLowerCase()
    const name = (device.device_name || '').trim().toLowerCase()
    const secs = Number.isFinite(device.reported_total_seconds)
      ? Math.max(0, Math.floor(device.reported_total_seconds))
      : 0

    if (
      platform === 'windows' ||
      platform === 'pc' ||
      platform === 'desktop' ||
      platform === 'win32' ||
      name.includes('pc') ||
      name.includes('windows') ||
      name.includes('пк')
    ) {
      pcSeconds += secs
      hasPc = true
    } else if (
      platform === 'ios' ||
      platform === 'iphone' ||
      name.includes('iphone') ||
      name.includes('ios')
    ) {
      iphoneSeconds += secs
      hasIphone = true
    } else {
      otherSeconds += secs
    }
  }

  return { pcSeconds, iphoneSeconds, otherSeconds, hasPc, hasIphone }
}

export interface ScreenTimeWeekPoint {
  date: string
  totalSeconds: number | null
  devices: ScreenTimeDeviceBreakdown[]
  hasData: boolean
}

/** Builds a complete week without turning missing API days into fake zeroes. */
export function buildWeeklyScreenTimePoints(
  days: ReadonlyArray<ScreenTimeDailyDay>,
  startDate: string,
  count = 7,
): ScreenTimeWeekPoint[] {
  const byDate = new Map(days.map((day) => [day.date, day]))
  return Array.from({ length: Math.max(0, count) }, (_, index) => {
    const date = addCalendarDaysIso(startDate, index)
    const day = byDate.get(date)
    return {
      date,
      totalSeconds: day ? Math.max(0, Math.floor(day.total_seconds)) : null,
      devices: day?.devices ?? [],
      hasData: Boolean(day),
    }
  })
}

export interface ScrubChartPoint {
  date: string
  x: number
  y: number | null
  totalSeconds: number | null
}

export interface ScrubChartPadding {
  top: number
  right: number
  bottom: number
  left: number
}

/** Calculates SVG coordinates and preserves nulls for days without a report. */
export function calculateScrubPoints(
  points: ReadonlyArray<ScreenTimeWeekPoint>,
  width: number,
  height: number,
  padding: ScrubChartPadding = { top: 16, right: 16, bottom: 24, left: 16 },
): ScrubChartPoint[] {
  const safeWidth = Math.max(0, width)
  const safeHeight = Math.max(0, height)
  const left = Math.min(Math.max(0, padding.left), safeWidth)
  const right = Math.min(Math.max(0, padding.right), safeWidth - left)
  const top = Math.min(Math.max(0, padding.top), safeHeight)
  const bottom = Math.min(Math.max(0, padding.bottom), safeHeight - top)
  const usableWidth = Math.max(0, safeWidth - left - right)
  const usableHeight = Math.max(0, safeHeight - top - bottom)
  const values = points
    .map((point) => point.totalSeconds)
    .filter((value): value is number => value !== null && Number.isFinite(value))
  const maxValue = Math.max(1, ...values)

  return points.map((point, index) => {
    const ratio = points.length <= 1 ? 0.5 : index / (points.length - 1)
    const x = left + ratio * usableWidth
    const totalSeconds = point.totalSeconds
    const y =
      totalSeconds === null || !Number.isFinite(totalSeconds)
        ? null
        : top + (1 - Math.max(0, totalSeconds) / maxValue) * usableHeight
    return { date: point.date, x, y, totalSeconds }
  })
}

/** Converts a pointer position inside the chart to the closest of the 7 dates. */
export function nearestPointIndex(
  points: ReadonlyArray<unknown>,
  x: number,
  width: number,
): number {
  if (points.length === 0 || width <= 0 || !Number.isFinite(x)) return -1
  const ratio = Math.min(1, Math.max(0, x / width))
  return Math.round(ratio * (points.length - 1))
}

/** Smooth SVG path through real points, breaking the line at missing days. */
export function buildSmoothLinePath(points: ReadonlyArray<ScrubChartPoint>): string {
  const runs: ScrubChartPoint[][] = []
  let current: ScrubChartPoint[] = []
  for (const point of points) {
    if (point.y === null) {
      if (current.length > 0) runs.push(current)
      current = []
    } else {
      current.push(point)
    }
  }
  if (current.length > 0) runs.push(current)

  return runs
    .map((run) => {
      const first = run[0]
      if (!first || first.y === null) return ''
      let path = `M ${first.x.toFixed(2)} ${first.y.toFixed(2)}`
      for (let index = 0; index < run.length - 1; index += 1) {
        const p0 = run[index - 1] ?? run[index]
        const p1 = run[index]
        const p2 = run[index + 1]
        const p3 = run[index + 2] ?? p2
        if (!p0 || !p1 || !p2 || p1.y === null || p2.y === null) continue
        const p0y = p0.y ?? p1.y
        const p3y = p3.y ?? p2.y
        const control1X = p1.x + (p2.x - p0.x) / 6
        const control1Y = p1.y + (p2.y - p0y) / 6
        const control2X = p2.x - (p3.x - p1.x) / 6
        const control2Y = p2.y - (p3y - p1.y) / 6
        path += ` C ${control1X.toFixed(2)} ${control1Y.toFixed(2)}, ${control2X.toFixed(2)} ${control2Y.toFixed(2)}, ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`
      }
      return path
    })
    .filter(Boolean)
    .join(' ')
}
