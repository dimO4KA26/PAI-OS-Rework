import { useState } from 'react'
import { Check, Flame, NotebookPen } from 'lucide-react'
import { getReadableErrorMessage } from '../api/client'
import { useHabitsQuery, useHabitNotesQuery, useToggleHabitMutation } from '../api/queries'
import type { HabitOut } from '../api/types'
import { triggerHaptic } from '../api/telegram'
import { useToast } from '../context/useToast'
import { localDateIsoInTimeZone, formatDateShortRu } from '../lib/time'
import { cn } from '../lib/cn'
import { EmptyState } from './EmptyState'
import { ErrorState } from './ErrorState'
import { AddButton } from './FormControls'
import { HabitForm } from './HabitForm'
import { SkeletonBlock } from './LoadingSkeleton'

export function HabitsDetails({ startCreating = false }: { startCreating?: boolean }) {
  const query = useHabitsQuery()
  const [creating, setCreating] = useState(startCreating)
  const toggleMutation = useToggleHabitMutation()
  const { showToast } = useToast()
  const today = localDateIsoInTimeZone()

  const toggleHabit = async (habit: HabitOut) => {
    try {
      await toggleMutation.mutateAsync({ habitId: habit.id, date: today })
      triggerHaptic(habit.done_today ? 'light' : 'success')
    } catch (error) {
      triggerHaptic('error')
      showToast({ message: getReadableErrorMessage(error), variant: 'error' })
    }
  }

  if (query.isPending) {
    return (
      <div className="space-y-3" aria-label="Загрузка привычек">
        <SkeletonBlock className="h-20 w-full" />
        <SkeletonBlock className="h-20 w-full" />
        <SkeletonBlock className="h-20 w-full" />
      </div>
    )
  }
  if (query.isError) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
  }
  const openForm = () => {
    triggerHaptic('selection')
    setCreating(true)
  }
  const form = creating ? <HabitForm onDone={() => setCreating(false)} onCancel={() => setCreating(false)} /> : null

  if (!query.data || query.data.length === 0) {
    return (
      form ?? (
        <EmptyState
          icon={Flame}
          title="Привычек пока нет"
          description="Добавьте первую привычку — здесь появятся серия, отметки и заметки."
          action={<AddButton onClick={openForm}>Добавить привычку</AddButton>}
        />
      )
    )
  }

  return (
    <div className="space-y-3">
      {form ?? (
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs leading-relaxed text-[#9CA3AF]">Отмечайте выполнение за сегодня.</p>
          <AddButton onClick={openForm}>Привычка</AddButton>
        </div>
      )}
      {query.data.map((habit) => (
        <section key={habit.id} className="rounded-2xl border border-[#232832] bg-[#0D0F12] p-3.5">
          <div className="flex items-start gap-3">
            <button
              type="button"
              aria-pressed={habit.done_today}
              disabled={toggleMutation.isPending}
              onClick={() => void toggleHabit(habit)}
              className={cn(
                'flex h-7 w-7 shrink-0 items-center justify-center rounded-full border transition-colors disabled:opacity-50',
                habit.done_today ? 'border-[#34D399] bg-[#34D399] text-[#0D0F12]' : 'border-[#3A4354] text-transparent',
              )}
              aria-label={habit.done_today ? `Отметить ${habit.name} невыполненной` : `Отметить ${habit.name} выполненной`}
            >
              <Check className="h-4 w-4" strokeWidth={3} />
            </button>
            <div className="min-w-0 flex-1">
              <div className="flex items-start justify-between gap-2">
                <h3 className="text-sm font-semibold text-[#F3F4F6]">{habit.name}</h3>
                <span className={cn('shrink-0 rounded-full px-2 py-0.5 text-[10px]', habit.done_today ? 'bg-[#34D399]/12 text-[#34D399]' : 'bg-[#232832] text-[#9CA3AF]')}>
                  {habit.done_today ? 'Выполнено' : 'Ожидает'}
                </span>
              </div>
              {habit.description && <p className="mt-1 text-xs leading-relaxed text-[#9CA3AF]">{habit.description}</p>}
            </div>
          </div>
          <HabitNotes habitId={habit.id} />
        </section>
      ))}
    </div>
  )
}

function HabitNotes({ habitId }: { habitId: number }) {
  const query = useHabitNotesQuery(habitId)
  if (query.isPending) return <SkeletonBlock className="mt-3 h-10 w-full" />
  if (query.isError) {
    return <ErrorState compact error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} className="mt-3" />
  }
  if (!query.data || query.data.length === 0) {
    return <p className="mt-3 flex items-center gap-1.5 text-[11px] text-[#9CA3AF]"><NotebookPen className="h-3.5 w-3.5" />Заметок пока нет</p>
  }
  return (
    <div className="mt-3 space-y-2 border-t border-[#232832] pt-3">
      {query.data.map((note) => (
        <div key={note.id} className="rounded-xl bg-[#14171D] p-2.5">
          <p className="whitespace-pre-wrap text-xs leading-relaxed text-[#F3F4F6]">{note.note}</p>
          <p className="num mt-1 text-[10px] text-[#9CA3AF]">{note.date ? formatDateShortRu(note.date) : 'Без даты'}</p>
        </div>
      ))}
    </div>
  )
}
