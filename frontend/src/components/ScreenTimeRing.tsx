import { useState } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import { formatDurationRu } from '../lib/screentime'

interface ScreenTimeRingProps {
  totalSeconds: number
  arcs: ReadonlyArray<import('../lib/screentime').RingArcGeometry>
  hasData: boolean
  selectedCategory: string | null
  onSelectCategory: (category: string | null) => void
  size?: number
}

/**
 * Interactive Screen Time SVG ring (ref 1048445775).
 * Clicking a sector springs it outward radially and updates center readout (time + percent).
 * Center text container uses pointer-events-none so it never blocks clicks on SVG arcs.
 */
export function ScreenTimeRing({
  totalSeconds,
  arcs,
  hasData,
  selectedCategory,
  onSelectCategory,
  size = 112,
}: ScreenTimeRingProps) {
  const shouldReduceMotion = useReducedMotion()
  const [hoveredCategory, setHoveredCategory] = useState<string | null>(null)

  const viewSize = 116
  const cx = viewSize / 2
  const cy = viewSize / 2
  const radius = 41
  const strokeWidth = 9.5
  const hitStrokeWidth = 20
  const centerHitRadius = 26

  const selectedArc = selectedCategory
    ? arcs.find((arc) => arc.category === selectedCategory) ?? null
    : null

  const displaySeconds = selectedArc ? selectedArc.seconds : totalSeconds
  const displayPercent = selectedArc ? selectedArc.percent : null
  const displayLabel = selectedArc ? selectedArc.label : hasData ? 'всего' : 'нет данных'

  const handleArcClick = (category: string) => {
    onSelectCategory(selectedCategory === category ? null : category)
  }

  return (
    <div
      className="relative mx-auto select-none"
      style={{ width: size, height: size }}
    >
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${viewSize} ${viewSize}`}
        className="overflow-visible"
        role="img"
        aria-label={
          hasData
            ? `Экран сегодня: ${formatDurationRu(displaySeconds)}`
            : 'Экран сегодня: данных пока нет'
        }
      >
        {/* Track background */}
        <circle
          cx={cx}
          cy={cy}
          r={radius}
          fill="none"
          stroke="#232832"
          strokeWidth={strokeWidth}
          strokeDasharray={hasData && arcs.length > 0 ? undefined : '4 4'}
        />

        {/* Inner transparent reset target inside the hole (never overlaps arcs) */}
        {selectedArc && (
          <circle
            cx={cx}
            cy={cy}
            r={centerHitRadius}
            fill="transparent"
            className="cursor-pointer"
            onClick={() => onSelectCategory(null)}
          />
        )}

        {hasData &&
          arcs.map((arc) => {
            const isSelected = selectedCategory === arc.category
            const isHovered = hoveredCategory === arc.category
            const isDimmed = selectedCategory !== null && !isSelected
            const shiftScale = isSelected ? 1 : isHovered && !selectedCategory ? 0.35 : 0
            const offsetX = arc.popOffsetX * shiftScale
            const offsetY = arc.popOffsetY * shiftScale

            return (
              <motion.g
                key={arc.category}
                animate={{
                  x: shouldReduceMotion ? 0 : offsetX,
                  y: shouldReduceMotion ? 0 : offsetY,
                  opacity: isDimmed ? 0.34 : 1,
                }}
                transition={
                  shouldReduceMotion
                    ? { duration: 0 }
                    : { type: 'spring', stiffness: 420, damping: 26 }
                }
                style={{ cursor: 'pointer' }}
                onClick={() => handleArcClick(arc.category)}
                onMouseEnter={() => setHoveredCategory(arc.category)}
                onMouseLeave={() => setHoveredCategory(null)}
              >
                {/* Visible colored arc */}
                {arc.isFullCircle ? (
                  <circle
                    cx={cx}
                    cy={cy}
                    r={radius}
                    fill="none"
                    stroke={arc.color}
                    strokeWidth={isSelected ? strokeWidth + 1.5 : strokeWidth}
                  />
                ) : (
                  <path
                    d={arc.pathD}
                    fill="none"
                    stroke={arc.color}
                    strokeWidth={isSelected ? strokeWidth + 1.5 : strokeWidth}
                    strokeLinecap="butt"
                  />
                )}

                {/* Wide invisible stroke hit area for effortless tapping */}
                {arc.isFullCircle ? (
                  <circle
                    cx={cx}
                    cy={cy}
                    r={radius}
                    fill="none"
                    stroke="transparent"
                    strokeWidth={hitStrokeWidth}
                    pointerEvents="stroke"
                  />
                ) : (
                  <path
                    d={arc.pathD}
                    fill="none"
                    stroke="transparent"
                    strokeWidth={hitStrokeWidth}
                    pointerEvents="stroke"
                  />
                )}
              </motion.g>
            )
          })}
      </svg>

      {/* Center readout — pointer-events-none guarantees SVG arcs always receive clicks */}
      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center px-3 text-center">
        <span
          className={`num font-semibold leading-tight text-[#F3F4F6] ${
            selectedArc ? 'text-[13px]' : 'text-[14px]'
          }`}
        >
          {hasData ? formatDurationRu(displaySeconds) : '—'}
        </span>
        {displayPercent !== null ? (
          <span className="num mt-0.5 text-[10px] font-medium leading-none text-[#34D399]">
            {displayPercent}%
          </span>
        ) : null}
        <span className="mt-0.5 max-w-[68px] truncate text-[10px] leading-none text-[#9CA3AF]">
          {displayLabel}
        </span>
      </div>
    </div>
  )
}
