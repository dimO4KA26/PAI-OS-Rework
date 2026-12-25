import type { ScreenTimeAppItem, ScreenTimeDeviceBreakdown } from '../api/types'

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
