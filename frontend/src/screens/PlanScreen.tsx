import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { Calendar, Inbox, Plus, X } from 'lucide-react'
import { getReadableErrorMessage } from '../api/client'
import { triggerHaptic } from '../api/telegram'
import { useTasksQuery } from '../api/queries'
import type { TaskCreateInput, TaskOut, TaskTab } from '../api/types'
import { EmptyState } from '../components/EmptyState'
import { ErrorState } from '../components/ErrorState'
import { PlanListSkeleton } from '../components/LoadingSkeleton'
import { TaskContextMenu } from '../components/TaskContextMenu'
import { TaskRow } from '../components/TaskRow'
import { useTaskActions } from '../hooks/useTaskActions'
import { cn } from '../lib/cn'
import { PLAN_TABS, getPlanTabMeta } from '../lib/plan'
import {
  buildQuickDueIso,
  formatTodayHeadingRu,
  localDateIsoInTimeZone,
  type QuickDuePreset,
} from '../lib/time'

type InlineDueChoice = 'none' | 'today' | 'tomorrow' | 'custom'

export function PlanScreen() {
  const [activeTab, setActiveTab] = useState<TaskTab>('active')
  const tabMeta = getPlanTabMeta(activeTab)

  const tasksQuery = useTasksQuery(activeTab)
  const {
    pendingTaskId,
    handleToggleComplete,
    handleReschedule,
    handleRename,
    handleDelete,
    handleCreateTask,
  } = useTaskActions()

  const [activeMenuTask, setActiveMenuTask] = useState<TaskOut | null>(null)

  // Inline quick-add form state
  const [title, setTitle] = useState('')
  const [dueChoice, setDueChoice] = useState<InlineDueChoice>('today')
  const [customDate, setCustomDate] = useState(() => localDateIsoInTimeZone())
  const [showDatePicker, setShowDatePicker] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)

  const todayHeading = formatTodayHeadingRu(new Date())

  // Sensible default due choice when switching tabs
  useEffect(() => {
    if (activeTab === 'someday') {
      setDueChoice('none')
      setShowDatePicker(false)
    } else if (dueChoice === 'none') {
      setDueChoice('today')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab])

  const handleTabSelect = (nextTab: TaskTab) => {
    triggerHaptic('selection')
    setActiveTab(nextTab)
  }

  const handleQuickAdd = async (e: React.FormEvent) => {
    e.preventDefault()
    const cleaned = title.trim()
    if (!cleaned) {
      setFormError('Введите название задачи')
      return
    }

    setSubmitting(true)
    setFormError(null)

    // No deadline chosen manually -> let the backend auto-detect a deadline
    // from the text; explicit choices win and are saved as-is.
    let input: TaskCreateInput
    if (dueChoice === 'none') {
      input = { title: cleaned, auto_parse_due: true }
    } else {
      let duePreset: QuickDuePreset = 'today'
      if (dueChoice === 'today') duePreset = 'today'
      else if (dueChoice === 'tomorrow') duePreset = 'tomorrow'
      else if (dueChoice === 'custom') duePreset = `date:${customDate}`
      input = {
        title: cleaned,
        due_at: buildQuickDueIso(duePreset),
        due_source: 'manual',
      }
    }

    try {
      await handleCreateTask(input)
      setTitle('')
      setShowDatePicker(false)
    } catch (err) {
      setFormError(getReadableErrorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  const tasks = tasksQuery.data ?? []

  return (
    <section className="space-y-4">
      {/* Header */}
      <header className="flex items-end justify-between gap-3 pt-1">
        <div>
          <p className="text-xs font-medium text-[#9CA3AF]">
            {todayHeading.weekday}, {todayHeading.dayMonth}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-[#F3F4F6]">План</h1>
        </div>
      </header>

      {/* Inline quick-add form right on screen */}
      <form
        onSubmit={(e) => void handleQuickAdd(e)}
        className="rounded-2xl border border-[#232832] bg-[#14171D] p-3"
      >
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={title}
            maxLength={512}
            disabled={submitting}
            onChange={(e) => {
              setTitle(e.target.value)
              if (formError) setFormError(null)
            }}
            placeholder={
              activeTab === 'someday' ? 'Задача на потом (без срока)…' : 'Быстро добавить задачу…'
            }
            aria-label="Новая задача"
            className="min-w-0 flex-1 rounded-xl border border-[#232832] bg-[#0D0F12] px-3 py-2.5 text-sm text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
          />
          <button
            type="submit"
            disabled={submitting}
            aria-label="Добавить задачу"
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[#34D399] text-[#0D0F12] transition-transform hover:bg-[#4ADE80] active:scale-95 disabled:opacity-50"
          >
            <Plus className="h-5 w-5" strokeWidth={2.5} />
          </button>
        </div>

        {/* Compact inline due selector (no window.prompt!) */}
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          <DueChip
            label="Сегодня"
            active={dueChoice === 'today'}
            onClick={() => {
              setDueChoice('today')
              setShowDatePicker(false)
            }}
          />
          <DueChip
            label="Завтра"
            active={dueChoice === 'tomorrow'}
            onClick={() => {
              setDueChoice('tomorrow')
              setShowDatePicker(false)
            }}
          />
          <DueChip
            label="Потом"
            active={dueChoice === 'none'}
            onClick={() => {
              setDueChoice('none')
              setShowDatePicker(false)
            }}
          />
          <button
            type="button"
            onClick={() => {
              setDueChoice('custom')
              setShowDatePicker((prev) => !prev)
            }}
            className={cn(
              'inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors',
              dueChoice === 'custom'
                ? 'border-[#34D399]/60 bg-[#34D399]/14 text-[#34D399]'
                : 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF] hover:text-[#F3F4F6]',
            )}
          >
            <Calendar className="h-3 w-3" />
            <span className="num">{dueChoice === 'custom' ? customDate : 'Дата'}</span>
          </button>
        </div>

        {dueChoice === 'none' && (
          <p className="mt-2 text-[11px] leading-relaxed text-[#6B7280]">
            Без даты сверху срок задачи определится из текста — например «позвонить маме через минуту».
          </p>
        )}

        {showDatePicker && (
          <div className="mt-2 flex items-center gap-2 rounded-xl border border-[#232832] bg-[#0D0F12] px-2.5 py-2">
            <input
              type="date"
              aria-label="Выбрать дату задачи"
              value={customDate}
              onChange={(e) => {
                setCustomDate(e.target.value)
                setDueChoice('custom')
              }}
              className="num min-w-0 flex-1 bg-transparent text-xs text-[#F3F4F6]"
            />
            <button
              type="button"
              aria-label="Скрыть выбор даты"
              onClick={() => setShowDatePicker(false)}
              className="text-[#9CA3AF] hover:text-[#F3F4F6]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {formError && <p className="mt-2 text-xs text-[#F87171]">{formError}</p>}
      </form>

      {/* 4 tabs: «Активные», «Потом», «Готово», «Срок» with spring layoutId indicator (ref 1731981197) */}
      <div
        role="tablist"
        aria-label="Фильтр задач План"
        className="grid grid-cols-4 gap-1 rounded-2xl border border-[#232832] bg-[#14171D] p-1"
      >
        {PLAN_TABS.map((tab) => {
          const isActive = tab.id === activeTab
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => handleTabSelect(tab.id)}
              className={cn(
                'relative rounded-xl px-2 py-2 text-[13px] font-medium transition-colors',
                isActive ? 'text-[#0D0F12] font-semibold' : 'text-[#9CA3AF] hover:text-[#F3F4F6]',
              )}
            >
              {isActive && (
                <motion.span
                  layoutId="plan-tab-indicator"
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                  className="absolute inset-0 rounded-xl bg-[#34D399]"
                />
              )}
              <span className="relative z-10">{tab.label}</span>
            </button>
          )
        })}
      </div>

      {/* Tab subtitle & count */}
      <div className="flex items-center justify-between px-0.5 text-xs text-[#9CA3AF]">
        <span>{tabMeta.subtitle}</span>
        {tasksQuery.data && (
          <span className="num font-medium text-[#F3F4F6]">{tasks.length}</span>
        )}
      </div>

      {/* Honest loading / error+retry / empty / list states */}
      {tasksQuery.isPending && <PlanListSkeleton />}

      {tasksQuery.isError && (
        <ErrorState
          error={tasksQuery.error}
          onRetry={() => void tasksQuery.refetch()}
          isRetrying={tasksQuery.isFetching}
        />
      )}

      {tasksQuery.isSuccess && tasks.length === 0 && (
        <EmptyState
          icon={Inbox}
          title={tabMeta.emptyTitle}
          description={tabMeta.emptyDescription}
        />
      )}

      {tasksQuery.isSuccess && tasks.length > 0 && (
        <div className="space-y-2">
          {tasks.map((task) => (
            <TaskRow
              key={task.id}
              task={task}
              variant="plan"
              disabled={pendingTaskId === task.id}
              onToggleComplete={(t) => void handleToggleComplete(t)}
              onOpenMenu={(t) => setActiveMenuTask(t)}
            />
          ))}
        </div>
      )}

      {/* Context menu for any task */}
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

function DueChip({
  label,
  active,
  onClick,
}: {
  label: string
  active: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={() => {
        triggerHaptic('selection')
        onClick()
      }}
      className={cn(
        'rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors',
        active
          ? 'border-[#34D399]/60 bg-[#34D399]/14 text-[#34D399]'
          : 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF] hover:text-[#F3F4F6]',
      )}
    >
      {label}
    </button>
  )
}
