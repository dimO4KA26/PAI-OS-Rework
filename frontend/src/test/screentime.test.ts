import { describe, expect, it } from 'vitest'
import {
  aggregateScreenTimeCategories,
  buildSmoothLinePath,
  buildWeeklyScreenTimePoints,
  calculateScrubPoints,
  computeRingArcs,
  describeArcPath,
  extractDeviceSplit,
  formatDurationRu,
  nearestPointIndex,
  polarToCartesian,
} from '../lib/screentime'
import type { ScreenTimeDailyDay } from '../api/types'

describe('formatDurationRu', () => {
  it('formats seconds, minutes, and hours cleanly', () => {
    expect(formatDurationRu(0)).toBe('0м')
    expect(formatDurationRu(-10)).toBe('0м')
    expect(formatDurationRu(42)).toBe('42с')
    expect(formatDurationRu(1800)).toBe('30м')
    expect(formatDurationRu(3600)).toBe('1ч')
    expect(formatDurationRu(5040)).toBe('1ч 24м')
    expect(formatDurationRu(7500)).toBe('2ч 5м')
  })
})

describe('aggregateScreenTimeCategories', () => {
  it('groups apps by category and sorts descending', () => {
    const slices = aggregateScreenTimeCategories(
      [
        { name: 'ChatGPT', duration_seconds: 1800, category: 'ai' },
        { name: 'Telegram', duration_seconds: 1200, category: 'communication' },
        { name: 'Claude', duration_seconds: 600, category: 'ai' },
      ],
      3600,
    )
    expect(slices).toHaveLength(2)
    expect(slices[0]).toMatchObject({ category: 'ai', seconds: 2400, percent: 67 })
    expect(slices[1]).toMatchObject({ category: 'communication', seconds: 1200, percent: 33 })
  })

  it('adds honest untracked slice when reported total exceeds sum of apps by >= 60s', () => {
    const slices = aggregateScreenTimeCategories(
      [{ name: 'Safari', duration_seconds: 600, category: 'internet' }],
      1200,
    )
    // On tie (600 vs 600), real app category precedes untracked remainder
    expect(slices.map((s) => s.category)).toEqual(['internet', 'untracked'])
    expect(slices[1].seconds).toBe(600)
    expect(slices[1].percent).toBe(50)
  })

  it('returns empty array when there is no real data', () => {
    expect(aggregateScreenTimeCategories([], 0)).toEqual([])
  })
})

describe('computeRingArcs', () => {
  it('returns empty array for empty slices', () => {
    expect(computeRingArcs([], { cx: 58, cy: 58, radius: 41 })).toEqual([])
  })

  it('handles single full-circle slice without degenerate arc path', () => {
    const arcs = computeRingArcs(
      [{ category: 'ai', label: 'ИИ', color: '#34D399', seconds: 1800, percent: 100 }],
      { cx: 58, cy: 58, radius: 41 },
    )
    expect(arcs).toHaveLength(1)
    expect(arcs[0].isFullCircle).toBe(true)
    expect(arcs[0].sweepAngle).toBe(360)
    expect(arcs[0].popOffsetX).toBe(0)
    expect(arcs[0].popOffsetY).toBeLessThan(0) // points upward (12 o'clock)
  })

  it('computes valid arcs, gaps, and outward pop vectors for multiple slices', () => {
    const arcs = computeRingArcs(
      [
        { category: 'ai', label: 'ИИ', color: '#34D399', seconds: 1800, percent: 50 },
        { category: 'video', label: 'Видео', color: '#FBBF24', seconds: 900, percent: 25 },
        { category: 'social', label: 'Соцсети', color: '#F472B6', seconds: 900, percent: 25 },
      ],
      { cx: 58, cy: 58, radius: 41, gapDegrees: 4, popDistance: 5 },
    )
    expect(arcs).toHaveLength(3)
    for (const arc of arcs) {
      expect(arc.isFullCircle).toBe(false)
      expect(arc.pathD).toMatch(/^M .+ A 41 41 0 [01] 0 /)
      expect(Math.hypot(arc.popOffsetX, arc.popOffsetY)).toBeCloseTo(5, 1)
    }
    // Sum of sweeps + gaps stays within 360 deg
    const totalSpan = arcs[arcs.length - 1].endAngle - arcs[0].startAngle
    expect(totalSpan).toBeLessThanOrEqual(360)
    expect(totalSpan).toBeGreaterThan(340)
  })

  it('computes polar coordinates and SVG arc paths accurately', () => {
    const top = polarToCartesian(50, 50, 40, 0)
    expect(top.x).toBeCloseTo(50, 3)
    expect(top.y).toBeCloseTo(10, 3)

    const right = polarToCartesian(50, 50, 40, 90)
    expect(right.x).toBeCloseTo(90, 3)
    expect(right.y).toBeCloseTo(50, 3)

    const path = describeArcPath(50, 50, 40, 0, 90)
    expect(path).toContain('A 40 40 0 0 0')
  })
})

describe('extractDeviceSplit', () => {
  it('separates PC and iPhone totals accurately', () => {
    const split = extractDeviceSplit([
      {
        device_id: 1,
        device_name: 'PC',
        platform: 'windows',
        collected_at: '2026-12-25T08:00:00Z',
        reported_total_seconds: 3600,
        computed_apps_total_seconds: 3600,
        discrepancy_seconds: 0,
        apps: [],
      },
      {
        device_id: 2,
        device_name: 'iPhone 15',
        platform: 'ios',
        collected_at: '2026-12-25T08:05:00Z',
        reported_total_seconds: 1800,
        computed_apps_total_seconds: 1800,
        discrepancy_seconds: 0,
        apps: [],
      },
    ])
    expect(split).toEqual({
      pcSeconds: 3600,
      iphoneSeconds: 1800,
      otherSeconds: 0,
      hasPc: true,
      hasIphone: true,
    })
  })
})

describe('weekly scrub chart helpers', () => {
  const day = (date: string, total_seconds: number): ScreenTimeDailyDay => ({
    date,
    total_seconds,
    reports_count: 1,
    devices: [],
  })

  it('keeps missing API days as null instead of inventing zeroes', () => {
    const points = buildWeeklyScreenTimePoints(
      [day('2026-12-20', 600), day('2026-12-22', 0)],
      '2026-12-19',
    )
    expect(points).toHaveLength(7)
    expect(points[1]).toMatchObject({ date: '2026-12-20', totalSeconds: 600, hasData: true })
    expect(points[2].totalSeconds).toBeNull()
    expect(points[3]).toMatchObject({ totalSeconds: 0, hasData: true })
  })

  it('calculates chart coordinates and nearest pointer index', () => {
    const points = buildWeeklyScreenTimePoints(
      [day('2026-12-19', 600), day('2026-12-21', 1200)],
      '2026-12-19',
    )
    const coordinates = calculateScrubPoints(points, 320, 160)
    expect(coordinates[0].x).toBe(16)
    expect(coordinates[6].x).toBe(304)
    expect(coordinates[1].y).toBeNull()
    expect(coordinates[2].y).toBe(16)
    expect(nearestPointIndex(points, 0, 320)).toBe(0)
    expect(nearestPointIndex(points, 160, 320)).toBe(3)
    expect(nearestPointIndex(points, 999, 320)).toBe(6)
    expect(nearestPointIndex([], 10, 320)).toBe(-1)
  })

  it('creates a smooth path without connecting across missing days', () => {
    const points = buildWeeklyScreenTimePoints(
      [day('2026-12-19', 600), day('2026-12-20', 900), day('2026-12-22', 300)],
      '2026-12-19',
    )
    const path = buildSmoothLinePath(calculateScrubPoints(points, 320, 160))
    expect(path).toContain(' C ')
    expect(path.match(/M /g)).toHaveLength(2)
  })
})
