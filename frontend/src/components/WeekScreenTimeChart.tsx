import { useId, useMemo, useRef, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'
import {
  buildSmoothLinePath,
  calculateScrubPoints,
  formatDurationRu,
  nearestPointIndex,
  type ScreenTimeWeekPoint,
} from '../lib/screentime'
import { cn } from '../lib/cn'

const WIDTH = 320
const HEIGHT = 160
const PADDING = { top: 16, right: 16, bottom: 24, left: 16 }

interface WeekScreenTimeChartProps {
  points: ReadonlyArray<ScreenTimeWeekPoint>
  selectedDate: string
  onSelectDate: (date: string) => void
}

function weekdayLabel(date: string): string {
  const value = new Intl.DateTimeFormat('ru-RU', { weekday: 'short', timeZone: 'UTC' })
    .format(new Date(`${date}T12:00:00Z`))
    .replace('.', '')
  return value
}

export function WeekScreenTimeChart({ points, selectedDate, onSelectDate }: WeekScreenTimeChartProps) {
  const gradientId = useId().replace(/:/g, '')
  const pointerActiveRef = useRef(false)
  const coordinates = useMemo(() => calculateScrubPoints(points, WIDTH, HEIGHT, PADDING), [points])
  const linePath = useMemo(() => buildSmoothLinePath(coordinates), [coordinates])
  const selectedIndex = Math.max(0, points.findIndex((point) => point.date === selectedDate))
  const selected = coordinates[selectedIndex]
  const selectedPoint = points[selectedIndex]
  const hasAnyData = points.some((point) => point.hasData)

  if (points.length === 0 || !selected || !selectedPoint) return null

  const selectPointer = (event: ReactPointerEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect()
    if (rect.width <= 0) return
    const svgX = ((event.clientX - rect.left) / rect.width) * WIDTH
    const index = nearestPointIndex(points, svgX - PADDING.left, WIDTH - PADDING.left - PADDING.right)
    const point = points[index]
    if (point) onSelectDate(point.date)
  }

  const handlePointerDown = (event: ReactPointerEvent<SVGSVGElement>) => {
    pointerActiveRef.current = true
    event.currentTarget.setPointerCapture(event.pointerId)
    selectPointer(event)
  }

  const handlePointerMove = (event: ReactPointerEvent<SVGSVGElement>) => {
    if (pointerActiveRef.current || event.buttons === 1) selectPointer(event)
  }

  const handleKeyDown = (event: ReactKeyboardEvent<SVGSVGElement>) => {
    let nextIndex: number | null = null
    if (event.key === 'ArrowLeft') nextIndex = Math.max(0, selectedIndex - 1)
    if (event.key === 'ArrowRight') nextIndex = Math.min(points.length - 1, selectedIndex + 1)
    if (event.key === 'Home') nextIndex = 0
    if (event.key === 'End') nextIndex = points.length - 1
    if (nextIndex === null) return
    event.preventDefault()
    const point = points[nextIndex]
    if (point) onSelectDate(point.date)
  }

  const selectedValue = selectedPoint.hasData && selectedPoint.totalSeconds !== null
    ? formatDurationRu(selectedPoint.totalSeconds)
    : 'нет данных'

  return (
    <div className="select-none">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="h-40 w-full cursor-ew-resize touch-none overflow-visible"
        role="slider"
        tabIndex={0}
        aria-label="Недельный график экранного времени"
        aria-valuemin={0}
        aria-valuemax={points.length - 1}
        aria-valuenow={selectedIndex}
        aria-valuetext={`${selectedPoint.date}: ${selectedValue}`}
        onKeyDown={handleKeyDown}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={() => { pointerActiveRef.current = false }}
        onPointerCancel={() => { pointerActiveRef.current = false }}
      >
        <defs>
          <linearGradient id={gradientId} x1="0" x2="1" y1="0" y2="0">
            <stop offset="0%" stopColor="#34D399" />
            <stop offset="55%" stopColor="#60A5FA" />
            <stop offset="100%" stopColor="#A78BFA" />
          </linearGradient>
        </defs>
        <line x1={PADDING.left} x2={WIDTH - PADDING.right} y1={HEIGHT - PADDING.bottom} y2={HEIGHT - PADDING.bottom} stroke="#232832" strokeWidth="1" />
        <line x1={PADDING.left} x2={WIDTH - PADDING.right} y1={PADDING.top} y2={PADDING.top} stroke="#232832" strokeWidth="1" strokeDasharray="2 6" />
        {linePath && (
          <path d={linePath} fill="none" stroke={`url(#${gradientId})`} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        )}
        {coordinates.map((point, index) =>
          point.y === null ? null : (
            <circle
              key={point.date}
              cx={point.x}
              cy={point.y}
              r={index === selectedIndex ? 5 : 3}
              fill={index === selectedIndex ? '#F3F4F6' : '#34D399'}
              stroke="#14171D"
              strokeWidth="2"
            />
          ),
        )}
        <line
          x1={selected.x}
          x2={selected.x}
          y1={PADDING.top - 5}
          y2={HEIGHT - PADDING.bottom + 4}
          stroke="#9CA3AF"
          strokeWidth="1.2"
          strokeDasharray="4 5"
          pointerEvents="none"
        />
        {selected.y !== null && (
          <circle cx={selected.x} cy={selected.y} r="8" fill="#34D399" fillOpacity="0.18" pointerEvents="none" />
        )}
      </svg>

      <div className="mt-1 grid grid-cols-7 gap-1">
        {points.map((point, index) => (
          <button
            key={point.date}
            type="button"
            onClick={() => onSelectDate(point.date)}
            className={cn(
              'rounded-lg px-0.5 py-1.5 text-center transition-colors',
              index === selectedIndex ? 'bg-[#34D399]/12 text-[#34D399]' : 'text-[#9CA3AF] hover:bg-[#0D0F12]',
            )}
            aria-label={`${point.date}: ${point.hasData ? formatDurationRu(point.totalSeconds ?? 0) : 'нет данных'}`}
          >
            <span className="block text-[10px]">{weekdayLabel(point.date)}</span>
            <span className="num mt-0.5 block text-[10px]">{point.date.slice(8, 10)}.{point.date.slice(5, 7)}</span>
          </button>
        ))}
      </div>
      <p className="mt-2 text-center text-[11px] text-[#9CA3AF]">
        {hasAnyData ? 'Тяните пальцем или используйте ← →' : 'За эту неделю отчётов пока нет'}
      </p>
    </div>
  )
}
