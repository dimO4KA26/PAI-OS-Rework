import { useMemo, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Check,
  ChevronDown,
  ListTodo,
  Monitor,
  RefreshCw,
  Smartphone,
  Sparkles,
} from 'lucide-react'
import {
  useRefreshTodaySummaryMutation,
  useScreenTimeCombinedQuery,
  useTodayQuery,
  useToggleHabitMutation,
} from '../api/queries'
import { getReadableErrorMessage } from '../api/client'
import { triggerHaptic } from '../api/telegram'
import type { HabitTodayOut, TaskOut } from '../api/types'
import { AppVersionFooter } from '../components/AppVersionFooter'
import { DayProgressRing } from '../components/DayProgressRing'
import { EmptyState } from '../components/EmptyState'
import { ErrorState } from '../components/ErrorState'
import { SkeletonBlock, TodaySkeleton } from '../components/LoadingSkeleton'
import { ScreenTimeRing } from '../components/ScreenTimeRing'
import { TaskContextMenu } from '../components/TaskContextMenu'
import { TaskRow } from '../components/TaskRow'
import { useToast } from '../context/useToast'
import { useTaskActions } from '../hooks/useTaskActions'
import { cn } from '../lib/cn'
import { calculateDayProgress, calculateHabitProgress, formatDoneOfTasksRu } from '../lib/progress'
import {
  aggregateScreenTimeCategories,
  computeRingArcs,
  extractDeviceSplit,
  formatDurationRu,
} from '../lib/screentime'
import { APP_TIMEZONE, formatTimeRu, formatTodayHeadingRu } from '../lib/time'

interface TodayScreenProps {
  onGoToPlan: () => void
}

export function TodayScreen({ onGoToPlan }: TodayScreenProps) {
  const todayQuery = useTodayQuery()
  const summary = todayQuery.data

  const screenTimeQuery = useScreenTimeCombinedQuery(summary?.date, Boolean(summary))
  const refreshSummaryMutation = useRefreshTodaySummaryMutation()
  const toggleHabitMutation = useToggleHabitMutation()
  const { showToast } = useToast()
  const {
    pendingTaskId,
    handleToggleComplete,
    handleReschedule,
    handleRename,
    handleDelete,
  } = useTaskActions()

  const [selectedCategory, setSelectedCategory] = useState<string | null>(null)
  const [summaryExpanded, setSummaryExpanded] = useState(false)
  const [activeMenuTask, setActiveMenuTask] = useState<TaskOut | null>(null)
  const [optimisticHabits, setOptimisticHabits] = useState<Record<number, boolean>>({})

  const heading = useMemo(
    () => formatTodayHeadingRu(summary?.date ?? new Date(), summary?.timezone ?? APP_TIMEZONE),
    [summary?.date, summary?.timezone],
  )

  const dayProgress = useMemo(() => {
    if (!summary) return calculateDayProgress(0, 0)
    return calculateDayProgress(
      summary.tasks_done ?? summary.done_today,
      summary.tasks_total ?? summary.total_today,
    )
  }, [summary])

  const screenTimeArcs = useMemo(() => {
    const combined = screenTimeQuery.data
    if (!combined) return []
    const slices = aggregateScreenTimeCategories(combined.top_apps, combined.total_seconds)
    return computeRingArcs(slices, { cx: 58, cy: 58, radius: 41, gapDegrees: 4, popDistance: 4.5 })
  }, [screenTimeQuery.data])

  const deviceSplit = useMemo(() => {
    if (!screenTimeQuery.data) return null
    return extractDeviceSplit(screenTimeQuery.data.devices)
  }, [screenTimeQuery.data])

  const effectiveHabits = useMemo(() => {
    const raw = summary?.habits ?? []
    return raw.map((h) => ({
      ...h,
      done_today: optimisticHabits[h.id] !== undefined ? optimisticHabits[h.id] : h.done_today,
    }))
  }, [summary?.habits, optimisticHabits])

  const habitProgress = useMemo(
    () => calculateHabitProgress(effectiveHabits),
    [effectiveHabits],
  )

  const clearOptimisticHabit = (habitId: number) => {
    setOptimisticHabits((prev) => {
      if (!(habitId in prev)) return prev
      const next = { ...prev }
      delete next[habitId]
      return next
    })
  }

  const handleHabitTap = async (habit: HabitTodayOut) => {
    const currentDone =
      optimisticHabits[habit.id] !== undefined ? optimisticHabits[habit.id] : habit.done_today
    const nextDone = !currentDone
    setOptimisticHabits((prev) => ({ ...prev, [habit.id]: nextDone }))
    triggerHaptic(nextDone ? 'success' : 'light')

    try {
      await toggleHabitMutation.mutateAsync({ habitId: habit.id, date: summary?.date })
    } catch (err) {
      triggerHaptic('error')
      showToast({
        message: getReadableErrorMessage(err),
        variant: 'error',
      })
    } finally {
      clearOptimisticHabit(habit.id)
    }
  }

  const handleRefreshSummary = async () => {
    triggerHaptic('light')
    try {
      const updated = await refreshSummaryMutation.mutateAsync()
      if (updated.ai_available === false) {
        showToast({
          message: updated.ai_error
            ? `ИИ-сводка недоступна: ${updated.ai_error}`
            : 'ИИ-сводка сейчас недоступна',
          variant: 'error',
        })
      } else if (updated.ai_summary) {
        triggerHaptic('success')
        showToast({ message: 'Сводка дня обновлена', variant: 'success' })
      }
    } catch (err) {
      triggerHaptic('error')
      showToast({
        message: getReadableErrorMessage(err),
        variant: 'error',
      })
    }
  }

  const tasks = summary?.tasks ?? []
  const screenTimeTotal =
    screenTimeQuery.data?.total_seconds ?? summary?.screen_time.total_seconds ?? 0
  const screenTimeHasData = Boolean(
    summary?.screen_time.has_data || (screenTimeQuery.data && screenTimeQuery.data.total_seconds > 0),
  )

  return (
    <section className="space-y-4">
      {/* Header: date/weekday in Europe/Chisinau + «Сегодня» */}
      <header className="flex items-end justify-between gap-3 pt-1">
        <div>
          <p className="text-xs font-medium text-[#9CA3AF]">
            {heading.weekday}, {heading.dayMonth}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-[#F3F4F6]">Сегодня</h1>
        </div>
        <span className="num rounded-full border border-[#232832] bg-[#14171D] px-2.5 py-1 text-[11px] text-[#9CA3AF]">
          {(summary?.timezone || APP_TIMEZONE).split('/')[1] || APP_TIMEZONE}
        </span>
      </header>

      {/* Loading state */}
      {todayQuery.isPending && <TodaySkeleton />}

      {/* Honest error state with working «Повторить» */}
      {todayQuery.isError && (
        <ErrorState
          error={todayQuery.error}
          onRetry={() => void todayQuery.refetch()}
          isRetrying={todayQuery.isFetching}
        />
      )}

      {/* Loaded real data */}
      {summary && (
        <>
          {/* Two compact cards side by side: «Выполнено» + «Экран сегодня» */}
          <div className="grid grid-cols-2 gap-3">
            {/* Card 1: «Выполнено» */}
            <article className="flex flex-col justify-between rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
              <div className="flex items-center justify-between gap-1">
                <h2 className="text-xs font-semibold text-[#F3F4F6]">Выполнено</h2>
              </div>

              <div className="my-2.5 flex justify-center">
                <DayProgressRing ratio={dayProgress.ratio} percent={dayProgress.percent} />
              </div>

              <p className="num text-center text-[11px] text-[#9CA3AF]">
                {formatDoneOfTasksRu(dayProgress.done, dayProgress.total)}
              </p>
            </article>

            {/* Card 2: «Экран сегодня» */}
            <article className="flex flex-col justify-between rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
              <div className="flex items-center justify-between gap-1">
                <h2 className="text-xs font-semibold text-[#F3F4F6]">Экран сегодня</h2>
                {selectedCategory && (
                  <button
                    type="button"
                    onClick={() => setSelectedCategory(null)}
                    className="text-[10px] font-medium text-[#34D399] hover:underline"
                  >
                    Сброс
                  </button>
                )}
              </div>

              <div className="my-1 flex justify-center">
                {screenTimeQuery.isPending ? (
                  <div className="flex h-[112px] w-[112px] items-center justify-center">
                    <SkeletonBlock className="h-20 w-20 rounded-full" />
                  </div>
                ) : screenTimeQuery.isError ? (
                  <div className="flex h-[112px] flex-col items-center justify-center text-center">
                    <p className="text-[11px] text-[#9CA3AF]">Ошибка загрузки</p>
                    <button
                      type="button"
                      onClick={() => void screenTimeQuery.refetch()}
                      className="mt-1.5 rounded-lg border border-[#34D399]/35 bg-[#34D399]/12 px-2.5 py-1 text-[11px] font-semibold text-[#34D399]"
                    >
                      Повторить
                    </button>
                  </div>
                ) : (
                  <ScreenTimeRing
                    totalSeconds={screenTimeTotal}
                    arcs={screenTimeArcs}
                    hasData={screenTimeHasData}
                    selectedCategory={selectedCategory}
                    onSelectCategory={(cat) => {
                      triggerHaptic('selection')
                      setSelectedCategory(cat)
                    }}
                  />
                )}
              </div>

              {/* PC / iPhone breakdown */}
              <div className="flex items-center justify-center gap-2.5 text-[11px] text-[#9CA3AF]">
                {deviceSplit && (deviceSplit.hasPc || deviceSplit.hasIphone) ? (
                  <>
                    <span className="inline-flex items-center gap-1">
                      <Monitor className="h-3 w-3 text-[#9CA3AF]" />
                      <span className="num text-[#F3F4F6]">
                        {deviceSplit.hasPc ? formatDurationRu(deviceSplit.pcSeconds) : '—'}
                      </span>
                    </span>
                    <span className="text-[#232832]">·</span>
                    <span className="inline-flex items-center gap-1">
                      <Smartphone className="h-3 w-3 text-[#9CA3AF]" />
                      <span className="num text-[#F3F4F6]">
                        {deviceSplit.hasIphone ? formatDurationRu(deviceSplit.iphoneSeconds) : '—'}
                      </span>
                    </span>
                  </>
                ) : (
                  <span className="text-[11px] text-[#9CA3AF]">
                    {screenTimeHasData ? 'Без разбивки устройств' : 'Отчётов пока нет'}
                  </span>
                )}
              </div>
            </article>
          </div>

          {/* Today tasks list */}
          <section className="space-y-2.5">
            <div className="flex items-center justify-between px-0.5">
              <h2 className="text-sm font-semibold text-[#F3F4F6]">Задачи на сегодня</h2>
              {tasks.length > 0 && (
                <span className="num text-xs text-[#9CA3AF]">
                  {dayProgress.done}/{dayProgress.total}
                </span>
              )}
            </div>

            {tasks.length === 0 ? (
              <EmptyState
                icon={ListTodo}
                title="На сегодня задач нет"
                description="Добавьте задачу на сегодня во вкладке «План»."
                compact
                action={
                  <button
                    type="button"
                    onClick={onGoToPlan}
                    className="rounded-xl border border-[#34D399]/35 bg-[#34D399]/12 px-3.5 py-1.5 text-xs font-semibold text-[#34D399] transition-colors hover:bg-[#34D399]/20"
                  >
                    Открыть План
                  </button>
                }
              />
            ) : (
              <div className="space-y-2">
                {tasks.map((task) => (
                  <TaskRow
                    key={task.id}
                    task={task}
                    variant="today"
                    disabled={pendingTaskId === task.id}
                    onToggleComplete={(t) => void handleToggleComplete(t)}
                    onOpenMenu={(t) => setActiveMenuTask(t)}
                  />
                ))}
              </div>
            )}
          </section>

          {/* Compact habits strip (1-tap check-in) */}
          <section className="rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[#F3F4F6]">Привычки сегодня</h2>
              {effectiveHabits.length > 0 && (
                <span className="num text-xs text-[#9CA3AF]">
                  {habitProgress.done}/{habitProgress.total}
                </span>
              )}
            </div>

            {effectiveHabits.length === 0 ? (
              <p className="mt-2.5 text-xs text-[#9CA3AF]">
                Активные привычки пока не добавлены.
              </p>
            ) : (
              <div className="mt-3 flex flex-wrap gap-2">
                {effectiveHabits.map((habit) => {
                  const isDone = habit.done_today
                  return (
                    <button
                      key={habit.id}
                      type="button"
                      disabled={toggleHabitMutation.isPending}
                      aria-pressed={isDone}
                      onClick={() => void handleHabitTap(habit)}
                      className={cn(
                        'inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium transition-all active:scale-95 disabled:opacity-60',
                        isDone
                          ? 'border-[#34D399]/55 bg-[#34D399]/14 text-[#34D399]'
                          : 'border-[#232832] bg-[#0D0F12] text-[#F3F4F6] hover:border-[#2E3543]',
                      )}
                    >
                      <span
                        className={cn(
                          'flex h-4 w-4 items-center justify-center rounded-full border transition-colors',
                          isDone
                            ? 'border-[#34D399] bg-[#34D399] text-[#0D0F12]'
                            : 'border-[#3A4354] bg-transparent',
                        )}
                      >
                        {isDone && <Check className="h-2.5 w-2.5" strokeWidth={3} />}
                      </span>
                      <span className="max-w-[140px] truncate">{habit.name}</span>
                    </button>
                  )
                })}
              </div>
            )}
          </section>

          {/* Collapsible «Сводка дня от ИИ» with refresh button */}
          <section className="overflow-hidden rounded-2xl border border-[#232832] bg-[#14171D]">
            <button
              type="button"
              aria-expanded={summaryExpanded}
              onClick={() => {
                triggerHaptic('selection')
                setSummaryExpanded((prev) => !prev)
              }}
              className="flex w-full items-center justify-between gap-3 px-4 py-3.5 text-left transition-colors hover:bg-[#191D25]/70"
            >
              <div className="flex min-w-0 items-center gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#34D399]/12 text-[#34D399]">
                  <Sparkles className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <h2 className="text-sm font-semibold text-[#F3F4F6]">Сводка дня от ИИ</h2>
                  <p className="truncate text-xs text-[#9CA3AF]">
                    {summary.ai_summary
                      ? summary.ai_stale
                        ? 'Есть изменения — можно обновить'
                        : 'Актуальна'
                      : summary.ai_stale
                        ? 'Данные обновились'
                        : 'Нажмите, чтобы открыть'}
                  </p>
                </div>
              </div>
              <motion.span
                animate={{ rotate: summaryExpanded ? 180 : 0 }}
                transition={{ duration: 0.2 }}
                className="text-[#9CA3AF]"
              >
                <ChevronDown className="h-4 w-4" />
              </motion.span>
            </button>

            <AnimatePresence initial={false}>
              {summaryExpanded && (
                <motion.div
                  initial={{ height: 0, opacity: 0 }}
                  animate={{ height: 'auto', opacity: 1 }}
                  exit={{ height: 0, opacity: 0 }}
                  transition={{ duration: 0.22, ease: 'easeOut' }}
                  className="overflow-hidden"
                >
                  <div className="space-y-3 border-t border-[#232832] px-4 py-3.5">
                    {summary.ai_summary ? (
                      <div className="space-y-2">
                        <p className="whitespace-pre-wrap text-sm leading-relaxed text-[#F3F4F6]">
                          {summary.ai_summary}
                        </p>
                        {summary.ai_generated_at && (
                          <p className="text-[11px] text-[#9CA3AF]">
                            Сформировано в{' '}
                            <span className="num text-[#F3F4F6]">
                              {formatTimeRu(summary.ai_generated_at, summary.timezone)}
                            </span>
                            {summary.ai_stale && (
                              <span className="ml-2 text-[#F87171]">· данные изменились</span>
                            )}
                          </p>
                        )}
                      </div>
                    ) : summary.ai_available === false ? (
                      <p className="text-xs leading-relaxed text-[#9CA3AF]">
                        ИИ-провайдер недоступен
                        {summary.ai_error ? `: ${summary.ai_error}` : ' или не настроен на сервере'}.
                      </p>
                    ) : summary.ai_stale ? (
                      <p className="text-xs leading-relaxed text-[#9CA3AF]">
                        Факты за сегодня обновились после прошлой сводки. Нажмите «Обновить», чтобы
                        получить свежую выжимку.
                      </p>
                    ) : (
                      <p className="text-xs leading-relaxed text-[#9CA3AF]">
                        Сводка за сегодня ещё не сформирована.
                      </p>
                    )}

                    <div className="flex items-center justify-end">
                      <button
                        type="button"
                        disabled={refreshSummaryMutation.isPending}
                        onClick={() => void handleRefreshSummary()}
                        className="inline-flex items-center gap-2 rounded-xl border border-[#34D399]/35 bg-[#34D399]/12 px-3.5 py-2 text-xs font-semibold text-[#34D399] transition-colors hover:bg-[#34D399]/20 active:scale-[0.98] disabled:opacity-50"
                      >
                        <RefreshCw
                          className={cn(
                            'h-3.5 w-3.5',
                            refreshSummaryMutation.isPending && 'animate-spin',
                          )}
                        />
                        <span>
                          {refreshSummaryMutation.isPending ? 'Обновление…' : 'Обновить'}
                        </span>
                      </button>
                    </div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </section>
        </>
      )}

      {/* Subtle app version line at the bottom of Today */}
      <AppVersionFooter />

      {/* Shared task context menu (long-press / ⋮) */}
      <TaskContextMenu
        task={activeMenuTask}
        onClose={() => setActiveMenuTask(null)}
        onToggleComplete={(t) => void handleToggleComplete(t)}
        onReschedule={(t, iso, label) => void handleReschedule(t, iso, label)}
        onRename={handleRename}
        onDelete={(t) => void handleDelete(t)}
      />
    </section>
  )
}
