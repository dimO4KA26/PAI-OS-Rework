import { CalendarDays } from 'lucide-react'
import { useHabitCalendarQuery } from '../api/queries'
import { localDateIsoInTimeZone } from '../lib/time'
import { cn } from '../lib/cn'
import { EmptyState } from './EmptyState'
import { ErrorState } from './ErrorState'
import { SkeletonBlock } from './LoadingSkeleton'

function monthLabel(month: string): string {
  const label = new Intl.DateTimeFormat('ru-RU', { month: 'long', timeZone: 'UTC' })
    .format(new Date(`${month}-01T12:00:00Z`))
  return label.charAt(0).toUpperCase() + label.slice(1)
}

function dayClass(percent: number): string {
  if (percent >= 100) return 'border-[#34D399]/60 bg-[#34D399]/25 text-[#F3F4F6]'
  if (percent >= 50) return 'border-[#34D399]/40 bg-[#34D399]/15 text-[#F3F4F6]'
  if (percent > 0) return 'border-[#34D399]/25 bg-[#34D399]/8 text-[#F3F4F6]'
  return 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF]'
}

export function CalendarDetails() {
  const today = localDateIsoInTimeZone()
  const month = today.slice(0, 7)
  const query = useHabitCalendarQuery(month)

  if (query.isPending) {
    return (
      <div className="grid grid-cols-7 gap-1.5" aria-label="Загрузка календаря">
        {Array.from({ length: 21 }, (_, index) => <SkeletonBlock key={index} className="h-12 w-full" />)}
      </div>
    )
  }
  if (query.isError) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
  }
  if (!query.data || query.data.total_active === 0) {
    return <EmptyState icon={CalendarDays} title="Календарь пока пуст" description="Добавьте активную привычку, чтобы увидеть реальную активность по дням." />
  }

  const days = query.data.days
  const firstWeekday = days.length > 0
    ? (new Date(`${days[0].date}T12:00:00Z`).getUTCDay() + 6) % 7
    : 0
  return (
    <div className="space-y-4">
      <div className="flex items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-[#F3F4F6]">{monthLabel(query.data.month)}</h3>
          <p className="mt-1 text-[11px] text-[#9CA3AF]">Цвет зависит от доли выполненных привычек</p>
        </div>
        <span className="num text-xs text-[#34D399]">{query.data.total_active} активных</span>
      </div>
      <div className="grid grid-cols-7 gap-1.5">
        {['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map((day) => <span key={day} className="text-center text-[10px] text-[#9CA3AF]">{day}</span>)}
        {Array.from({ length: firstWeekday }, (_, index) => <span key={`empty-${index}`} aria-hidden="true" />)}
        {days.map((day) => (
          <div
            key={day.date}
            title={`${day.date}: ${day.completed} из ${day.total}`}
            className={cn('flex min-h-12 flex-col items-center justify-center rounded-lg border px-1 py-1.5', dayClass(day.percent))}
          >
            <span className="num text-[11px] font-semibold">{day.date.slice(8, 10)}</span>
            <span className="num mt-0.5 text-[9px] opacity-80">{day.completed}/{day.total}</span>
          </div>
        ))}
      </div>
      <div className="flex items-center justify-between text-[10px] text-[#9CA3AF]">
        <span>Меньше</span>
        <span className="flex gap-1">
          {[0, 25, 50, 75, 100].map((percent) => <span key={percent} className={cn('h-3 w-3 rounded-sm border', dayClass(percent))} />)}
        </span>
        <span>Больше</span>
      </div>
      <p className="text-[11px] leading-relaxed text-[#9CA3AF]">Дни без данных backend не заполняются выдуманными значениями.</p>
    </div>
  )
}
