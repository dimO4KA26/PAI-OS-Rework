import { useMemo, useState } from 'react'
import { Monitor, Smartphone } from 'lucide-react'
import { useScreenTimeCombinedQuery, useScreenTimeDailyQuery } from '../api/queries'
import type { ScreenTimeDeviceBreakdown } from '../api/types'
import { aggregateScreenTimeCategories, computeRingArcs, extractDeviceSplit, formatDurationRu, getCategoryStyle, buildWeeklyScreenTimePoints } from '../lib/screentime'
import { addCalendarDaysIso, formatTodayHeadingRu, localDateIsoInTimeZone } from '../lib/time'
import { EmptyState } from './EmptyState'
import { ErrorState } from './ErrorState'
import { ScreenTimeRing } from './ScreenTimeRing'
import { SkeletonBlock } from './LoadingSkeleton'
import { WeekScreenTimeChart } from './WeekScreenTimeChart'

const EMPTY_DEVICES: ReadonlyArray<ScreenTimeDeviceBreakdown> = []

interface ScreenTimeDetailsProps {
  today?: string
  open: boolean
}

export function ScreenTimeDetails({ today: todayProp, open }: ScreenTimeDetailsProps) {
  const today = todayProp ?? localDateIsoInTimeZone()
  const weekStart = addCalendarDaysIso(today, -6)
  const [selectedDate, setSelectedDate] = useState(today)
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null)
  const dailyQuery = useScreenTimeDailyQuery(weekStart, today, open)
  const combinedQuery = useScreenTimeCombinedQuery(selectedDate, open)
  const points = useMemo(
    () => buildWeeklyScreenTimePoints(dailyQuery.data?.days ?? [], weekStart),
    [dailyQuery.data, weekStart],
  )
  const selectedDay = points.find((point) => point.date === selectedDate)
  const combined = combinedQuery.data
  const devices = combined?.devices ?? selectedDay?.devices ?? EMPTY_DEVICES
  const split = useMemo(() => extractDeviceSplit(devices), [devices])
  const displayTotal = combined ? combined.total_seconds : selectedDay?.totalSeconds ?? null
  const hasData = combined
    ? combined.reports_count > 0 || combined.total_seconds > 0
    : Boolean(selectedDay?.hasData)
  const arcs = useMemo(() => {
    if (!combined) return []
    const slices = aggregateScreenTimeCategories(combined.top_apps, combined.total_seconds)
    return computeRingArcs(slices, { cx: 58, cy: 58, radius: 41, gapDegrees: 4, popDistance: 4.5 })
  }, [combined])

  const selectDate = (date: string) => {
    setSelectedDate(date)
    setSelectedCategory(null)
  }
  const heading = formatTodayHeadingRu(selectedDate)

  return (
    <div className="space-y-5">
      <section>
        <div className="mb-3 flex items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-[#F3F4F6]">Недельный scrub-график</h3>
            <p className="mt-0.5 text-[11px] text-[#9CA3AF]">Реальные отчёты /screen-time/reports/daily</p>
          </div>
          {dailyQuery.isFetching && <span className="text-[11px] text-[#9CA3AF]">Обновляем…</span>}
        </div>

        {dailyQuery.isPending ? (
          <div className="space-y-3" aria-label="Загрузка недельного Screen Time">
            <SkeletonBlock className="h-40 w-full" />
            <SkeletonBlock className="h-16 w-full" />
          </div>
        ) : dailyQuery.isError ? (
          <ErrorState error={dailyQuery.error} onRetry={() => void dailyQuery.refetch()} isRetrying={dailyQuery.isFetching} compact />
        ) : (
          <>
            <div className="mb-2 flex items-end justify-between gap-3 rounded-2xl border border-[#232832] bg-[#0D0F12] p-3.5">
              <div>
                <p className="text-xs text-[#9CA3AF]">{heading.full}</p>
                <p className="num mt-1 text-xl font-semibold text-[#F3F4F6]">
                  {hasData && displayTotal !== null ? formatDurationRu(displayTotal) : 'Нет данных'}
                </p>
              </div>
              <DeviceSplit devices={devices} split={split} compact />
            </div>
            <WeekScreenTimeChart points={points} selectedDate={selectedDate} onSelectDate={selectDate} />
          </>
        )}
      </section>

      <section className="border-t border-[#232832] pt-4">
        <div className="mb-3">
          <h3 className="text-sm font-semibold text-[#F3F4F6]">По категориям</h3>
          <p className="mt-0.5 text-[11px] text-[#9CA3AF]">{heading.dayMonth} · нажмите на сегмент кольца</p>
        </div>
        {combinedQuery.isPending ? (
          <div className="flex justify-center py-5" aria-label="Загрузка категорий Screen Time">
            <SkeletonBlock className="h-28 w-28 rounded-full" />
          </div>
        ) : combinedQuery.isError ? (
          <ErrorState error={combinedQuery.error} onRetry={() => void combinedQuery.refetch()} isRetrying={combinedQuery.isFetching} compact />
        ) : combined ? (
          <>
            <div className="flex items-center justify-center gap-5">
              <ScreenTimeRing
                totalSeconds={combined.total_seconds}
                arcs={arcs}
                hasData={combined.reports_count > 0 || combined.total_seconds > 0}
                selectedCategory={selectedCategory}
                onSelectCategory={setSelectedCategory}
                size={124}
              />
              <DeviceSplit devices={devices} split={split} />
            </div>
            {combined.top_apps.length > 0 ? (
              <div className="mt-4 space-y-1.5">
                {combined.top_apps.slice(0, 6).map((app) => (
                  <div key={app.name} className="flex items-center justify-between gap-3 rounded-xl bg-[#0D0F12] px-3 py-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: getCategoryStyle(app.category).color }} />
                      <span className="truncate text-xs text-[#F3F4F6]">{app.name}</span>
                      <span className="shrink-0 text-[10px] text-[#9CA3AF]">{getCategoryStyle(app.category).label}</span>
                    </div>
                    <span className="num shrink-0 text-[11px] text-[#9CA3AF]">{formatDurationRu(app.duration_seconds)}</span>
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState compact icon={Smartphone} title="Приложений не передано" description="Устройства отправили общее время без списка приложений." />
            )}
          </>
        ) : null}
      </section>
    </div>
  )
}

function DeviceSplit({
  devices,
  split,
  compact = false,
}: {
  devices: ReadonlyArray<ScreenTimeDeviceBreakdown>
  split: ReturnType<typeof extractDeviceSplit>
  compact?: boolean
}) {
  if (devices.length === 0) return <p className="text-[11px] text-[#9CA3AF]">Нет отчётов устройств</p>
  return (
    <div className={compact ? 'flex flex-wrap justify-end gap-2' : 'space-y-2'}>
      {split.hasIphone && (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[#0D0F12] px-2 py-1 text-[11px] text-[#9CA3AF]">
          <Smartphone className="h-3.5 w-3.5" />iPhone <span className="num text-[#F3F4F6]">{formatDurationRu(split.iphoneSeconds)}</span>
        </span>
      )}
      {split.hasPc && (
        <span className="inline-flex items-center gap-1.5 rounded-lg bg-[#0D0F12] px-2 py-1 text-[11px] text-[#9CA3AF]">
          <Monitor className="h-3.5 w-3.5" />Windows <span className="num text-[#F3F4F6]">{formatDurationRu(split.pcSeconds)}</span>
        </span>
      )}
      {!split.hasIphone && !split.hasPc && split.otherSeconds > 0 && (
        <span className="num text-[11px] text-[#9CA3AF]">Другое: {formatDurationRu(split.otherSeconds)}</span>
      )}
    </div>
  )
}
