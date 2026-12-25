import { useMemo, useState, type ReactNode } from 'react'
import { CalendarDays, ChevronRight, Clock3, Dumbbell, Flame, Monitor, Smartphone } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import {
  useHabitCalendarQuery,
  useHabitsQuery,
  useScreenTimeCombinedQuery,
  useWorkoutSessionsQuery,
} from '../api/queries'
import { BottomSheet } from '../components/BottomSheet'
import { CalendarDetails } from '../components/CalendarDetails'
import { EmptyState } from '../components/EmptyState'
import { ErrorState } from '../components/ErrorState'
import { AddButton } from '../components/FormControls'
import { HabitsDetails } from '../components/HabitsDetails'
import { SkeletonBlock } from '../components/LoadingSkeleton'
import { ScreenTimeDetails } from '../components/ScreenTimeDetails'
import { WorkoutDetails } from '../components/WorkoutDetails'
import { triggerHaptic } from '../api/telegram'
import {
  calculateHabitProgress,
  calculateHabitStreak,
  getLatestWorkout,
  mapHeatmapDays,
  type HeatmapCell,
} from '../lib/progress'
import { extractDeviceSplit, formatDurationRu } from '../lib/screentime'
import { formatDateShortRu, localDateIsoInTimeZone, previousMonthIso } from '../lib/time'
import { cn } from '../lib/cn'

type ProgressDetail = 'workout' | 'habits' | 'calendar' | 'screenTime'

const DETAIL_TITLES: Record<ProgressDetail, string> = {
  workout: 'Тренировка',
  habits: 'Привычки и заметки',
  calendar: 'Календарь активности',
  screenTime: 'Экранное время',
}

export function ProgressScreen() {
  const today = localDateIsoInTimeZone()
  const currentMonth = today.slice(0, 7)
  const previousMonth = previousMonthIso(today)
  const workoutsQuery = useWorkoutSessionsQuery()
  const habitsQuery = useHabitsQuery()
  const currentCalendarQuery = useHabitCalendarQuery(currentMonth)
  const previousCalendarQuery = useHabitCalendarQuery(previousMonth)
  const screenTimeQuery = useScreenTimeCombinedQuery(today)
  const [detail, setDetail] = useState<ProgressDetail | null>(null)
  const [detailOpen, setDetailOpen] = useState(false)
  const [detailCreate, setDetailCreate] = useState(false)

  const latestWorkout = getLatestWorkout(workoutsQuery.data ?? [])
  const habits = habitsQuery.data ?? []
  const habitProgress = calculateHabitProgress(habits)
  const calendarDays = useMemo(
    () => [...(previousCalendarQuery.data?.days ?? []), ...(currentCalendarQuery.data?.days ?? [])],
    [previousCalendarQuery.data, currentCalendarQuery.data],
  )
  const streak = useMemo(() => calculateHabitStreak(calendarDays, today), [calendarDays, today])
  const heatmapCells = useMemo(() => mapHeatmapDays(calendarDays, today, 14), [calendarDays, today])
  const screenDevices = useMemo(() => screenTimeQuery.data?.devices ?? [], [screenTimeQuery.data])
  const screenSplit = useMemo(() => extractDeviceSplit(screenDevices), [screenDevices])
  const screenHasData = Boolean(
    screenTimeQuery.data && (screenTimeQuery.data.reports_count > 0 || screenTimeQuery.data.total_seconds > 0),
  )

  const habitsError = habitsQuery.isError
    ? habitsQuery.error
    : currentCalendarQuery.isError
      ? currentCalendarQuery.error
      : previousCalendarQuery.isError
        ? previousCalendarQuery.error
        : null
  const habitsLoading = habitsQuery.isPending || currentCalendarQuery.isPending || previousCalendarQuery.isPending
  const calendarError = currentCalendarQuery.isError ? currentCalendarQuery.error : previousCalendarQuery.isError ? previousCalendarQuery.error : null
  const calendarLoading = currentCalendarQuery.isPending || previousCalendarQuery.isPending

  /** `create` opens the sheet straight on the «add» form. */
  const openDetail = (next: ProgressDetail, create = false) => {
    triggerHaptic('selection')
    setDetail(next)
    setDetailCreate(create)
    setDetailOpen(true)
  }
  const retryHabits = () => {
    void habitsQuery.refetch()
    void currentCalendarQuery.refetch()
    void previousCalendarQuery.refetch()
  }
  const retryCalendar = () => {
    void currentCalendarQuery.refetch()
    void previousCalendarQuery.refetch()
  }

  return (
    <section className="space-y-4">
      <header className="pt-1">
        <p className="text-xs font-medium text-[#9CA3AF]">Тренировки, привычки и экран</p>
        <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-[#F3F4F6]">Прогресс</h1>
      </header>

      <div className="grid grid-cols-2 gap-3">
        <ProgressCard
          title="Тренировки"
          subtitle="Последняя сессия"
          icon={Dumbbell}
          onOpen={() => openDetail('workout')}
          loading={workoutsQuery.isPending}
          hasError={workoutsQuery.isError}
          error={workoutsQuery.error}
          onRetry={() => void workoutsQuery.refetch()}
          isRetrying={workoutsQuery.isFetching}
        >
          {latestWorkout ? (
            <div>
              <p className="num text-[11px] text-[#9CA3AF]">{latestWorkout.date}</p>
              <p className="num mt-2 text-2xl font-semibold text-[#F3F4F6]">{latestWorkout.summary.total_sets}</p>
              <p className="mt-0.5 text-[11px] text-[#9CA3AF]">подходов · <span className="num">{latestWorkout.summary.total_reps}</span> повторов</p>
              {latestWorkout.duration_seconds !== null && <p className="num mt-2 text-[11px] text-[#34D399]">{formatDurationRu(latestWorkout.duration_seconds)}</p>}
            </div>
          ) : (
            <EmptyState
              compact
              icon={Dumbbell}
              title="Пока нет сессий"
              action={<AddButton onClick={() => openDetail('workout', true)}>Добавить</AddButton>}
            />
          )}
        </ProgressCard>

        <ProgressCard
          title="Привычки"
          subtitle="Серия и сегодня"
          icon={Flame}
          onOpen={() => openDetail('habits')}
          loading={habitsLoading}
          hasError={Boolean(habitsError)}
          error={habitsError}
          onRetry={retryHabits}
          isRetrying={habitsQuery.isFetching || currentCalendarQuery.isFetching || previousCalendarQuery.isFetching}
        >
          {habits.length > 0 ? (
            <div>
              <div className="flex items-end gap-1.5">
                <span className="num text-2xl font-semibold text-[#F3F4F6]">{streak.days}{streak.truncated ? '+' : ''}</span>
                <span className="pb-1 text-[11px] text-[#9CA3AF]">дн. серии</span>
              </div>
              <p className="num mt-2 text-[11px] text-[#34D399]">{habitProgress.done}/{habitProgress.total} сегодня</p>
              <p className="mt-2 truncate text-[11px] text-[#9CA3AF]">{habits[0]?.name}{habits.length > 1 ? ` и ещё ${habits.length - 1}` : ''}</p>
            </div>
          ) : (
            <EmptyState
              compact
              icon={Flame}
              title="Привычек нет"
              action={<AddButton onClick={() => openDetail('habits', true)}>Добавить</AddButton>}
            />
          )}
        </ProgressCard>

        <ProgressCard
          title="Календарь"
          subtitle="14 дней активности"
          icon={CalendarDays}
          onOpen={() => openDetail('calendar')}
          loading={calendarLoading}
          hasError={Boolean(calendarError)}
          error={calendarError}
          onRetry={retryCalendar}
          isRetrying={currentCalendarQuery.isFetching || previousCalendarQuery.isFetching}
        >
          <div>
            <div className="grid grid-cols-[repeat(14,minmax(0,1fr))] gap-1" aria-label="Тепловая карта за 14 дней">
              {heatmapCells.map((cell) => <HeatmapCellView key={cell.date} cell={cell} />)}
            </div>
            <div className="mt-3 flex items-center justify-between text-[10px] text-[#9CA3AF]">
              <span>{formatDateShortRu(`${heatmapCells[0]?.date ?? today}T12:00:00Z`)}</span>
              <span className="num">14 дней</span>
            </div>
          </div>
        </ProgressCard>

        <ProgressCard
          title="Экранное время"
          subtitle="Сегодня · устройства"
          icon={Clock3}
          onOpen={() => openDetail('screenTime')}
          loading={screenTimeQuery.isPending}
          hasError={screenTimeQuery.isError}
          error={screenTimeQuery.error}
          onRetry={() => void screenTimeQuery.refetch()}
          isRetrying={screenTimeQuery.isFetching}
        >
          {screenTimeQuery.data && screenHasData ? (
            <div>
              <p className="num text-2xl font-semibold text-[#F3F4F6]">{formatDurationRu(screenTimeQuery.data.total_seconds)}</p>
              <p className="mt-0.5 text-[11px] text-[#9CA3AF]">всего сегодня</p>
              <div className="mt-3 space-y-1.5">
                {screenSplit.hasIphone && <MiniDevice icon={Smartphone} label="iPhone" seconds={screenSplit.iphoneSeconds} />}
                {screenSplit.hasPc && <MiniDevice icon={Monitor} label="Windows" seconds={screenSplit.pcSeconds} />}
                {!screenSplit.hasIphone && !screenSplit.hasPc && <p className="text-[11px] text-[#9CA3AF]">Без разбивки устройств</p>}
              </div>
            </div>
          ) : screenTimeQuery.data ? (
            <EmptyState compact icon={Clock3} title="Отчётов пока нет" description="Данные появятся после отчёта с устройства." />
          ) : null}
        </ProgressCard>
      </div>

      <BottomSheet
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        title={detail ? DETAIL_TITLES[detail] : 'Прогресс'}
      >
        {detail === 'workout' && <WorkoutDetails startCreating={detailCreate} />}
        {detail === 'habits' && <HabitsDetails startCreating={detailCreate} />}
        {detail === 'calendar' && <CalendarDetails />}
        {detail === 'screenTime' && <ScreenTimeDetails today={today} open={detailOpen} />}
      </BottomSheet>
    </section>
  )
}

function ProgressCard({
  title,
  subtitle,
  icon: Icon,
  onOpen,
  loading,
  hasError,
  error,
  onRetry,
  isRetrying,
  children,
}: {
  title: string
  subtitle: string
  icon: LucideIcon
  onOpen: () => void
  loading: boolean
  hasError: boolean
  error: unknown
  onRetry: () => void
  isRetrying: boolean
  children: ReactNode
}) {
  return (
    <article className="min-w-0 rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
      <button type="button" onClick={onOpen} className="flex w-full items-start gap-2 text-left" aria-label={`Открыть ${title}`}>
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#34D399]/12 text-[#34D399]"><Icon className="h-4 w-4" /></span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-xs font-semibold text-[#F3F4F6]">{title}</span>
          <span className="mt-0.5 block truncate text-[10px] text-[#9CA3AF]">{subtitle}</span>
        </span>
        <ChevronRight className="h-4 w-4 shrink-0 text-[#9CA3AF]" />
      </button>
      <div className="mt-3 min-h-[76px]">
        {loading ? (
          <div className="space-y-2" aria-label={`Загрузка ${title}`}><SkeletonBlock className="h-4 w-16" /><SkeletonBlock className="h-7 w-24" /><SkeletonBlock className="h-3 w-full" /></div>
        ) : hasError ? (
          <ErrorState compact error={error} onRetry={onRetry} isRetrying={isRetrying} />
        ) : children}
      </div>
    </article>
  )
}

function HeatmapCellView({ cell }: { cell: HeatmapCell }) {
  const percent = cell.percent ?? 0
  return (
    <span
      title={cell.hasData ? `${cell.date}: ${cell.completed} из ${cell.total}` : `${cell.date}: нет данных`}
      className={cn(
        'aspect-square min-h-2 rounded-[3px] border',
        !cell.hasData
          ? 'border-[#232832] bg-[#0D0F12]'
          : percent >= 100
            ? 'border-[#34D399]/60 bg-[#34D399]/30'
            : percent >= 50
              ? 'border-[#34D399]/40 bg-[#34D399]/18'
              : percent > 0
                ? 'border-[#34D399]/25 bg-[#34D399]/10'
                : 'border-[#232832] bg-[#0D0F12]',
      )}
    />
  )
}

function MiniDevice({ icon: Icon, label, seconds }: { icon: LucideIcon; label: string; seconds: number }) {
  return (
    <span className="flex items-center gap-1.5 text-[10px] text-[#9CA3AF]">
      <Icon className="h-3 w-3" />{label}<span className="num text-[#F3F4F6]">{formatDurationRu(seconds)}</span>
    </span>
  )
}
