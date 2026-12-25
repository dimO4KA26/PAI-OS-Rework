import { useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import { Dumbbell, Moon, Timer } from 'lucide-react'
import { useWorkoutSessionsQuery } from '../api/queries'
import type { WorkoutSessionOut } from '../api/types'
import { triggerHaptic } from '../api/telegram'
import { EmptyState } from './EmptyState'
import { ErrorState } from './ErrorState'
import { AddButton } from './FormControls'
import { SkeletonBlock } from './LoadingSkeleton'
import { WorkoutForm } from './WorkoutForm'
import { useStoredWorkoutDraft } from '../hooks/useWorkoutDraft'
import { getLatestWorkout } from '../lib/progress'
import { countDraftSets, isWorkoutDraftDirty } from '../lib/progressForms'
import { formatDurationRu } from '../lib/screentime'
import { formatTodayHeadingRu, localDateIsoInTimeZone } from '../lib/time'
import { cn } from '../lib/cn'

export function WorkoutDetails({ startCreating = false }: { startCreating?: boolean }) {
  const query = useWorkoutSessionsQuery()
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [creating, setCreating] = useState(startCreating)
  const storedDraft = useStoredWorkoutDraft()
  const today = localDateIsoInTimeZone()
  const sessions = query.data ?? []
  const latest = getLatestWorkout(sessions)
  const selected = sessions.find((session) => session.id === selectedId) ?? latest
  const hasDraft = storedDraft !== null && isWorkoutDraftDirty(storedDraft, today)
  const draftSets = storedDraft ? countDraftSets(storedDraft) : 0

  const openForm = () => {
    triggerHaptic('selection')
    setCreating(true)
  }
  const addButton = (
    <AddButton onClick={openForm}>{hasDraft ? 'Продолжить черновик' : 'Добавить тренировку'}</AddButton>
  )

  if (query.isPending) {
    return (
      <div className="space-y-3" aria-label="Загрузка тренировок">
        <SkeletonBlock className="h-20 w-full" />
        <SkeletonBlock className="h-32 w-full" />
        <SkeletonBlock className="h-32 w-full" />
      </div>
    )
  }
  if (query.isError) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
  }
  if (creating) {
    return (
      <WorkoutForm
        today={today}
        onMinimize={() => setCreating(false)}
        onSaved={(session) => {
          setSelectedId(session.id)
          setCreating(false)
        }}
      />
    )
  }
  if (!selected) {
    return (
      <EmptyState
        icon={Dumbbell}
        title="Тренировок пока нет"
        description="Запишите первую тренировку — упражнения, подходы и вес."
        action={addButton}
      />
    )
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs leading-relaxed text-[#9CA3AF]">
          {hasDraft ? (
            <>
              Есть несохранённый черновик
              {draftSets > 0 && (
                <>
                  {' · подходов: '}
                  <span className="num text-[#F3F4F6]">{draftSets}</span>
                </>
              )}
            </>
          ) : (
            'Сохранённые тренировки'
          )}
        </p>
        {addButton}
      </div>
      <WorkoutSessionDetails key={selected.id} session={selected} sessions={sessions} selectedId={selected.id} onSelect={setSelectedId} />
    </div>
  )
}

function WorkoutSessionDetails({
  session,
  sessions,
  selectedId,
  onSelect,
}: {
  session: WorkoutSessionOut
  sessions: ReadonlyArray<WorkoutSessionOut>
  selectedId: number
  onSelect: (id: number) => void
}) {
  const [completedSets, setCompletedSets] = useState<ReadonlySet<string>>(new Set())
  const [flash, setFlash] = useState<{ key: string; token: number } | null>(null)
  const flashTimerRef = useRef<number | null>(null)
  const flashTokenRef = useRef(0)

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current)
    }
  }, [])

  const toggleSet = (key: string) => {
    setCompletedSets((previous) => {
      const next = new Set(previous)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
    flashTokenRef.current += 1
    setFlash({ key, token: flashTokenRef.current })
    if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current)
    flashTimerRef.current = window.setTimeout(() => setFlash(null), 450)
    triggerHaptic('light')
  }

  const heading = formatTodayHeadingRu(session.date)
  return (
    <div className="space-y-4">
      {sessions.length > 1 && (
        <div className="flex gap-2 overflow-x-auto pb-1">
          {sessions.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelect(item.id)}
              className={cn(
                'num shrink-0 rounded-xl border px-3 py-2 text-[11px]',
                item.id === selectedId
                  ? 'border-[#34D399]/50 bg-[#34D399]/12 text-[#34D399]'
                  : 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF]',
              )}
            >
              {item.date}
            </button>
          ))}
        </div>
      )}

      <div className="grid grid-cols-2 gap-2">
        <Metric label="Подходы" value={String(session.summary.total_sets)} />
        <Metric label="Повторения" value={String(session.summary.total_reps)} />
        <Metric label="Длительность" value={session.duration_seconds ? formatDurationRu(session.duration_seconds) : '—'} />
        <Metric label="Тоннаж" value={session.summary.tonnage_kg === null ? '—' : `${session.summary.tonnage_kg} кг`} />
      </div>
      <p className="text-xs text-[#9CA3AF]">{heading.full}</p>

      <div className="flex flex-wrap gap-2 text-[11px] text-[#9CA3AF]">
        {session.sleep_hours !== null && <span className="inline-flex items-center gap-1 rounded-lg bg-[#0D0F12] px-2 py-1"><Moon className="h-3 w-3" /><span className="num">{session.sleep_hours} ч</span></span>}
        {session.sleep_quality !== null && <span className="rounded-lg bg-[#0D0F12] px-2 py-1">Сон <span className="num">{session.sleep_quality}/5</span></span>}
        {session.body_weight_kg !== null && <span className="rounded-lg bg-[#0D0F12] px-2 py-1">Вес <span className="num">{session.body_weight_kg} кг</span></span>}
      </div>

      {session.notes && <p className="whitespace-pre-wrap rounded-xl bg-[#0D0F12] p-3 text-xs leading-relaxed text-[#F3F4F6]">{session.notes}</p>}
      {session.ai_review && (
        <section className="rounded-2xl border border-[#34D399]/20 bg-[#34D399]/6 p-3.5">
          <h3 className="text-xs font-semibold text-[#34D399]">Разбор тренера</h3>
          <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-[#F3F4F6]">{session.ai_review}</p>
        </section>
      )}

      <div>
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-[#F3F4F6]">Упражнения и подходы</h3>
          <Timer className="h-4 w-4 text-[#9CA3AF]" />
        </div>
        <p className="mt-1 text-[11px] leading-relaxed text-[#9CA3AF]">
          Backend не хранит статус выполнения подхода. Пометка ниже существует только в этой открытой шторке и не сохраняется.
        </p>
        <div className="mt-3 space-y-3">
          {session.summary.exercises.map((exercise) => (
            <section key={exercise.exercise_id} className="rounded-2xl border border-[#232832] bg-[#0D0F12] p-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h4 className="text-sm font-semibold text-[#F3F4F6]">{exercise.name}</h4>
                  <p className="num mt-1 text-[11px] text-[#9CA3AF]">{exercise.sets_count} подходов · {exercise.total_reps} повторов</p>
                </div>
                {exercise.avg_rir !== null && <span className="num rounded-lg bg-[#34D399]/10 px-2 py-1 text-[11px] text-[#34D399]">RIR {exercise.avg_rir}</span>}
              </div>
              <div className="mt-3 space-y-2">
                {exercise.sets.map((set, index) => {
                  const key = `${exercise.exercise_id}:${index}`
                  return (
                    <SetRow
                      key={key}
                      setNumber={index + 1}
                      reps={set.reps}
                      weight={set.added_weight_kg}
                      rir={set.rir}
                      completed={completedSets.has(key)}
                      flashing={flash?.key === key ? flash.token : null}
                      onToggle={() => toggleSet(key)}
                    />
                  )
                })}
              </div>
            </section>
          ))}
          {session.summary.exercises.length === 0 && <p className="text-xs text-[#9CA3AF]">В этой сессии нет сохранённых подходов.</p>}
        </div>
      </div>
    </div>
  )
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-[#232832] bg-[#0D0F12] p-3">
      <p className="text-[10px] text-[#9CA3AF]">{label}</p>
      <p className="num mt-1 text-sm font-semibold text-[#F3F4F6]">{value}</p>
    </div>
  )
}

function SetRow({
  setNumber,
  reps,
  weight,
  rir,
  completed,
  flashing,
  onToggle,
}: {
  setNumber: number
  reps: number
  weight: number
  rir: number | null
  completed: boolean
  flashing: number | null
  onToggle: () => void
}) {
  const reduceMotion = useReducedMotion()
  return (
    <motion.button
      type="button"
      aria-pressed={completed}
      onClick={onToggle}
      className={cn(
        'relative flex w-full items-center justify-between overflow-hidden rounded-xl border px-3 py-2.5 text-left transition-colors',
        completed ? 'border-[#34D399]/55 bg-[#34D399]/12' : 'border-[#232832] bg-[#14171D]',
      )}
    >
      {flashing !== null && !reduceMotion && (
        <motion.span
          key={flashing}
          initial={{ opacity: 0.38 }}
          animate={{ opacity: 0 }}
          transition={{ duration: 0.45, ease: 'easeOut' }}
          className="pointer-events-none absolute inset-0 bg-[#34D399]"
        />
      )}
      <span className="relative z-10 flex items-center gap-2 text-xs text-[#F3F4F6]">
        <span className={cn('flex h-4 w-4 items-center justify-center rounded-full border', completed ? 'border-[#34D399] bg-[#34D399] text-[#0D0F12]' : 'border-[#3A4354]')}>
          {completed && <span className="text-[10px] font-bold">✓</span>}
        </span>
        Подход <span className="num">{setNumber}</span>
      </span>
      <span className="num relative z-10 text-[11px] text-[#9CA3AF]">
        {reps} повт.{weight > 0 ? ` · +${weight} кг` : ''}{rir !== null ? ` · RIR ${rir}` : ''}
      </span>
    </motion.button>
  )
}
