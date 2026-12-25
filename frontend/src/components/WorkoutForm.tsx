import { useMemo, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { Search, Trash2, X } from 'lucide-react'
import { getReadableErrorMessage } from '../api/client'
import {
  useCreateExerciseMutation,
  useCreateWorkoutSessionMutation,
  useExercisesQuery,
} from '../api/queries'
import type { ExerciseOut, WorkoutSessionOut } from '../api/types'
import { triggerHaptic } from '../api/telegram'
import { useToast } from '../context/useToast'
import {
  getStoredWorkoutDraft,
  setStoredWorkoutDraft,
  useStoredWorkoutDraft,
} from '../hooks/useWorkoutDraft'
import {
  EXERCISE_NAME_FIELD,
  MOVEMENT_PATTERN_OPTIONS,
  MUSCLE_GROUP_OPTIONS,
  NAME_MAX_LENGTH,
  WEIGHT_MODE_OPTIONS,
  WORKOUT_FIELDS,
  addExerciseBlock,
  addSetToBlock,
  buildExercisePayload,
  buildWorkoutPayload,
  countDraftSets,
  emptyExerciseDraft,
  emptyWorkoutDraft,
  insertBlock,
  isWorkoutDraftDirty,
  muscleGroupLabel,
  removeBlock,
  removeSetFromBlock,
  setFieldId,
  suggestMovementPattern,
  updateSetInBlock,
  weightFieldLabel,
  type WorkoutBlockDraft,
  type WorkoutDraft,
  type WorkoutSetDraft,
} from '../lib/progressForms'
import { cn } from '../lib/cn'
import { ErrorState } from './ErrorState'
import {
  AddButton,
  FormError,
  OptionChips,
  PrimaryButton,
  SecondaryButton,
  TextAreaField,
  TextField,
} from './FormControls'
import { SkeletonBlock } from './LoadingSkeleton'

const SLEEP_QUALITY_OPTIONS = [1, 2, 3, 4, 5].map((value) => ({ value, label: String(value) }))

interface WorkoutFormProps {
  /** Today in Europe/Chisinau, YYYY-MM-DD. */
  today: string
  onSaved: (session: WorkoutSessionOut) => void
  /** Hides the form; the draft stays in memory. */
  onMinimize: () => void
}

/** «New workout» form: POST /api/v1/workouts/sessions. */
export function WorkoutForm({ today, onSaved, onMinimize }: WorkoutFormProps) {
  const stored = useStoredWorkoutDraft()
  const blank = useMemo(() => emptyWorkoutDraft(today), [today])
  const draft = stored ?? blank
  const exercisesQuery = useExercisesQuery()
  const exercises = useMemo(() => exercisesQuery.data ?? [], [exercisesQuery.data])
  const exerciseById = useMemo(() => new Map(exercises.map((item) => [item.id, item])), [exercises])
  const mutation = useCreateWorkoutSessionMutation()
  const { showToast } = useToast()
  const [error, setError] = useState<{ message: string; field: string | null } | null>(null)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [confirmReset, setConfirmReset] = useState(false)

  const busy = mutation.isPending
  const dirty = isWorkoutDraftDirty(draft, today)
  const setsCount = countDraftSets(draft)
  const addedIds = useMemo(() => new Set(draft.blocks.map((block) => block.exerciseId)), [draft.blocks])

  const update = (change: (current: WorkoutDraft) => WorkoutDraft) => {
    setStoredWorkoutDraft(change(getStoredWorkoutDraft() ?? blank))
    setError(null)
  }
  const fieldError = (id: string) => (error?.field === id ? error.message : null)

  const pickExercise = (exerciseId: number) => {
    update((current) => addExerciseBlock(current, exerciseId))
    setPickerOpen(false)
    triggerHaptic('light')
  }

  const deleteBlock = (block: WorkoutBlockDraft, index: number, name: string) => {
    update((current) => removeBlock(current, block.id))
    triggerHaptic('light')
    showToast({
      message: `«${name}» убрано`,
      actionLabel: 'Вернуть',
      onAction: () => {
        const current = getStoredWorkoutDraft()
        if (current) setStoredWorkoutDraft(insertBlock(current, block, index))
      },
    })
  }

  const resetDraft = () => {
    setStoredWorkoutDraft(null)
    setError(null)
    setConfirmReset(false)
    setPickerOpen(false)
    triggerHaptic('light')
  }

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    if (draft.blocks.length > 0 && !exercisesQuery.data) {
      setError({ message: 'Список упражнений ещё не загрузился. Попробуйте ещё раз через пару секунд', field: null })
      triggerHaptic('error')
      return
    }
    const result = buildWorkoutPayload(draft, exercises)
    if (!result.ok) {
      setError({ message: result.error, field: result.field })
      triggerHaptic('error')
      if (result.field) document.getElementById(result.field)?.focus()
      return
    }
    setError(null)
    try {
      const created = await mutation.mutateAsync(result.payload)
      setStoredWorkoutDraft(null)
      triggerHaptic('success')
      showToast({ message: 'Тренировка сохранена', variant: 'success' })
      onSaved(created)
    } catch (cause) {
      setError({ message: getReadableErrorMessage(cause), field: null })
      triggerHaptic('error')
    }
  }

  // The keyboard «Go» key must not save a half-filled workout.
  const blockImplicitSubmit = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.key === 'Enter' && event.target instanceof HTMLInputElement) event.preventDefault()
  }

  return (
    <form
      onSubmit={(event) => void handleSubmit(event)}
      onKeyDown={blockImplicitSubmit}
      aria-label="Новая тренировка"
      noValidate
      className="space-y-4"
    >
      <section className="space-y-3 rounded-2xl border border-[#232832] bg-[#0D0F12]/60 p-3.5">
        <h3 className="text-sm font-semibold text-[#F3F4F6]">Новая тренировка</h3>
        <div className="grid grid-cols-2 gap-3">
          <TextField
            id={WORKOUT_FIELDS.date}
            label="Дата"
            type="date"
            numeric
            value={draft.date}
            disabled={busy}
            error={fieldError(WORKOUT_FIELDS.date)}
            onChange={(date) => update((current) => ({ ...current, date }))}
          />
          <TextField
            id={WORKOUT_FIELDS.duration}
            label="Длительность, мин"
            inputMode="numeric"
            numeric
            placeholder="—"
            value={draft.durationMinutes}
            disabled={busy}
            error={fieldError(WORKOUT_FIELDS.duration)}
            onChange={(durationMinutes) => update((current) => ({ ...current, durationMinutes }))}
          />
          <TextField
            id={WORKOUT_FIELDS.bodyWeight}
            label="Вес тела, кг"
            inputMode="decimal"
            numeric
            placeholder="—"
            value={draft.bodyWeightKg}
            disabled={busy}
            error={fieldError(WORKOUT_FIELDS.bodyWeight)}
            onChange={(bodyWeightKg) => update((current) => ({ ...current, bodyWeightKg }))}
          />
          <TextField
            id={WORKOUT_FIELDS.sleepHours}
            label="Сон, ч"
            inputMode="decimal"
            numeric
            placeholder="—"
            value={draft.sleepHours}
            disabled={busy}
            error={fieldError(WORKOUT_FIELDS.sleepHours)}
            onChange={(sleepHours) => update((current) => ({ ...current, sleepHours }))}
          />
        </div>
        <OptionChips
          label="Качество сна (необязательно)"
          options={SLEEP_QUALITY_OPTIONS}
          value={draft.sleepQuality}
          numeric
          allowClear
          disabled={busy}
          onChange={(sleepQuality) => update((current) => ({ ...current, sleepQuality }))}
        />
        <TextAreaField
          id={WORKOUT_FIELDS.notes}
          label="Заметка (необязательно)"
          value={draft.notes}
          maxLength={4000}
          disabled={busy}
          placeholder="Самочувствие, боль, техника"
          onChange={(notes) => update((current) => ({ ...current, notes }))}
        />
      </section>

      <section className="space-y-3">
        <div>
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-sm font-semibold text-[#F3F4F6]">Упражнения и подходы</h3>
            {setsCount > 0 && (
              <span className="text-[11px] text-[#9CA3AF]">
                подходов: <span className="num text-[#F3F4F6]">{setsCount}</span>
              </span>
            )}
          </div>
          {setsCount > 0 && (
            <p className="mt-1 text-[11px] leading-relaxed text-[#9CA3AF]">
              Вес и RIR можно не заполнять. RIR — сколько повторов осталось в запасе.
            </p>
          )}
        </div>

        {draft.blocks.map((block, index) => {
          const exercise = exerciseById.get(block.exerciseId)
          const name = exercise?.name ?? (exercisesQuery.isPending ? 'Загрузка…' : 'Упражнение удалено')
          return (
            <ExerciseBlock
              key={block.id}
              block={block}
              name={name}
              exercise={exercise}
              disabled={busy}
              errorField={error?.field ?? null}
              errorMessage={error?.message ?? null}
              onAddSet={() => {
                update((current) => addSetToBlock(current, block.id))
                triggerHaptic('light')
              }}
              onChangeSet={(setId, patch) => update((current) => updateSetInBlock(current, block.id, setId, patch))}
              onRemoveSet={(setId) => update((current) => removeSetFromBlock(current, block.id, setId))}
              onRemove={() => deleteBlock(block, index, name)}
            />
          )
        })}

        {pickerOpen ? (
          <ExercisePicker
            query={exercisesQuery}
            addedIds={addedIds}
            onPick={pickExercise}
            onClose={() => setPickerOpen(false)}
          />
        ) : (
          <div>
            <AddButton
              id={WORKOUT_FIELDS.addExercise}
              wide
              disabled={busy}
              onClick={() => {
                setPickerOpen(true)
                setError(null)
                triggerHaptic('selection')
              }}
            >
              Добавить упражнение
            </AddButton>
            {draft.blocks.length === 0 && !fieldError(WORKOUT_FIELDS.addExercise) && (
              <p className="mt-2 text-center text-[11px] leading-relaxed text-[#9CA3AF]">
                Выберите упражнение из своего списка или создайте новое.
              </p>
            )}
          </div>
        )}
      </section>

      <div className="space-y-2">
        <FormError message={error?.message ?? null} />
        <PrimaryButton type="submit" busy={busy} className="w-full">
          Сохранить тренировку
        </PrimaryButton>
        {confirmReset ? (
          <div
            ref={(element) => element?.scrollIntoView({ block: 'nearest' })}
            className="rounded-xl border border-[#F87171]/25 bg-[#F87171]/8 p-3"
          >
            <p className="text-xs text-[#F3F4F6]">Удалить всё, что введено в этой тренировке?</p>
            <div className="mt-2.5 flex gap-2">
              <SecondaryButton tone="danger" onClick={resetDraft} className="flex-1">
                Да, очистить
              </SecondaryButton>
              <SecondaryButton onClick={() => setConfirmReset(false)} className="flex-1">
                Оставить
              </SecondaryButton>
            </div>
          </div>
        ) : (
          <div className="flex gap-2">
            <SecondaryButton onClick={onMinimize} disabled={busy} className="flex-1">
              {dirty ? 'Свернуть в черновик' : 'Отмена'}
            </SecondaryButton>
            {dirty && (
              <SecondaryButton tone="danger" onClick={() => setConfirmReset(true)} disabled={busy}>
                Очистить
              </SecondaryButton>
            )}
          </div>
        )}
      </div>
    </form>
  )
}

function ExerciseBlock({
  block,
  name,
  exercise,
  disabled,
  errorField,
  errorMessage,
  onAddSet,
  onChangeSet,
  onRemoveSet,
  onRemove,
}: {
  block: WorkoutBlockDraft
  name: string
  exercise: ExerciseOut | undefined
  disabled: boolean
  errorField: string | null
  errorMessage: string | null
  onAddSet: () => void
  onChangeSet: (setId: string, patch: Partial<Omit<WorkoutSetDraft, 'id'>>) => void
  onRemoveSet: (setId: string) => void
  onRemove: () => void
}) {
  const weightLabel = weightFieldLabel(exercise?.weight_mode)
  const blockHasError = block.sets.some((set) =>
    (['reps', 'weight', 'rir'] as const).some((field) => setFieldId(set.id, field) === errorField),
  )
  return (
    <section className="rounded-2xl border border-[#232832] bg-[#0D0F12] p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h4 className="truncate text-sm font-semibold text-[#F3F4F6]">{name}</h4>
          {exercise && <p className="mt-0.5 text-[11px] text-[#9CA3AF]">{muscleGroupLabel(exercise.muscle_group)}</p>}
        </div>
        <IconButton label={`Убрать упражнение ${name}`} disabled={disabled} onClick={onRemove}>
          <Trash2 className="h-4 w-4" />
        </IconButton>
      </div>

      <div className="mt-3 grid grid-cols-[1.25rem_1fr_1fr_1fr_2.25rem] items-center gap-x-2 gap-y-2">
        <span />
        <span className="text-[10px] text-[#9CA3AF]">Повторы</span>
        <span className="text-[10px] text-[#9CA3AF]">{weightLabel}</span>
        <span className="text-[10px] text-[#9CA3AF]">RIR</span>
        <span />
        {block.sets.map((set, index) => (
          <SetRow
            key={set.id}
            set={set}
            number={index + 1}
            weightLabel={weightLabel}
            disabled={disabled}
            errorField={errorField}
            onChange={(patch) => onChangeSet(set.id, patch)}
            onRemove={() => onRemoveSet(set.id)}
          />
        ))}
      </div>
      {blockHasError && errorMessage && (
        <p className="mt-2 text-[11px] leading-relaxed text-[#F87171]">{errorMessage}</p>
      )}

      <div className="mt-3">
        <AddButton onClick={onAddSet} disabled={disabled}>
          Подход
        </AddButton>
      </div>
    </section>
  )
}

function SetRow({
  set,
  number,
  weightLabel,
  disabled,
  errorField,
  onChange,
  onRemove,
}: {
  set: WorkoutSetDraft
  number: number
  weightLabel: string
  disabled: boolean
  errorField: string | null
  onChange: (patch: Partial<Omit<WorkoutSetDraft, 'id'>>) => void
  onRemove: () => void
}) {
  const cell = (field: 'reps' | 'weight' | 'rir', label: string, value: string, apply: (next: string) => void, decimal: boolean) => {
    const id = setFieldId(set.id, field)
    const invalid = errorField === id
    return (
      <input
        id={id}
        value={value}
        disabled={disabled}
        inputMode={decimal ? 'decimal' : 'numeric'}
        autoComplete="off"
        maxLength={7}
        placeholder={field === 'reps' ? '0' : '—'}
        aria-label={`Подход ${number}: ${label}`}
        aria-invalid={invalid}
        onChange={(event) => apply(event.target.value)}
        className={cn(
          'num w-full min-w-0 rounded-xl border bg-[#14171D] px-2 py-2.5 text-center text-sm text-[#F3F4F6] placeholder-[#6B7280] transition-colors disabled:opacity-50',
          invalid ? 'border-[#F87171] focus-visible:outline-[#F87171]!' : 'border-[#232832] focus:border-[#34D399]',
        )}
      />
    )
  }
  return (
    <>
      <span className="num text-center text-[11px] text-[#9CA3AF]">{number}</span>
      {cell('reps', 'повторы', set.reps, (reps) => onChange({ reps }), false)}
      {cell('weight', weightLabel, set.weightKg, (weightKg) => onChange({ weightKg }), true)}
      {cell('rir', 'RIR', set.rir, (rir) => onChange({ rir }), true)}
      <IconButton label={`Удалить подход ${number}`} disabled={disabled} onClick={onRemove}>
        <X className="h-4 w-4" />
      </IconButton>
    </>
  )
}

function IconButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string
  disabled: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-[#9CA3AF] transition-colors hover:bg-[#232832] hover:text-[#F87171] disabled:opacity-50"
    >
      {children}
    </button>
  )
}

function ExercisePicker({
  query,
  addedIds,
  onPick,
  onClose,
}: {
  query: UseQueryResult<ExerciseOut[], unknown>
  addedIds: ReadonlySet<number>
  onPick: (exerciseId: number) => void
  onClose: () => void
}) {
  const [search, setSearch] = useState('')
  const [creatingChoice, setCreatingChoice] = useState<boolean | null>(null)
  const [draft, setDraft] = useState(emptyExerciseDraft)
  const [error, setError] = useState<string | null>(null)
  const createMutation = useCreateExerciseMutation()

  const exercises = useMemo(
    () => [...(query.data ?? [])].sort((a, b) => a.name.localeCompare(b.name, 'ru')),
    [query.data],
  )
  const needle = search.trim().toLowerCase()
  const visible = needle ? exercises.filter((item) => item.name.toLowerCase().includes(needle)) : exercises
  // With an empty directory the only useful action is to create the first exercise.
  const creating = creatingChoice ?? (query.isSuccess && exercises.length === 0)
  const busy = createMutation.isPending

  const startCreating = () => {
    setDraft((current) => ({ ...current, name: current.name || search.trim() }))
    setCreatingChoice(true)
    setError(null)
  }

  const createExercise = async () => {
    if (busy) return
    const result = buildExercisePayload(draft, exercises.map((item) => item.name))
    if (!result.ok) {
      setError(result.error)
      triggerHaptic('error')
      if (result.field) document.getElementById(result.field)?.focus()
      return
    }
    setError(null)
    try {
      const created = await createMutation.mutateAsync(result.payload)
      onPick(created.id)
    } catch (cause) {
      setError(getReadableErrorMessage(cause))
      triggerHaptic('error')
    }
  }

  return (
    <section className="space-y-3 rounded-2xl border border-[#34D399]/25 bg-[#0D0F12] p-3">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-sm font-semibold text-[#F3F4F6]">{creating ? 'Новое упражнение' : 'Выберите упражнение'}</h4>
        <IconButton label="Закрыть выбор упражнения" disabled={busy} onClick={onClose}>
          <X className="h-4 w-4" />
        </IconButton>
      </div>

      {query.isPending ? (
        <div className="space-y-2" aria-label="Загрузка упражнений">
          <SkeletonBlock className="h-10 w-full" />
          <SkeletonBlock className="h-10 w-full" />
        </div>
      ) : query.isError ? (
        <ErrorState compact error={query.error} onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
      ) : creating ? (
        <div className="space-y-3">
          <TextField
            id={EXERCISE_NAME_FIELD}
            label="Название"
            value={draft.name}
            maxLength={NAME_MAX_LENGTH}
            disabled={busy}
            placeholder="Например: жим лёжа"
            enterKeyHint="done"
            onChange={(name) => {
              setDraft((current) => ({ ...current, name }))
              setError(null)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                void createExercise()
              }
            }}
          />
          <OptionChips
            label="Группа мышц"
            options={MUSCLE_GROUP_OPTIONS}
            value={draft.muscleGroup}
            disabled={busy}
            onChange={(muscleGroup) => {
              if (muscleGroup === null) return
              setDraft((current) => ({
                ...current,
                muscleGroup,
                movementPattern: suggestMovementPattern(muscleGroup, current.movementPattern),
              }))
            }}
          />
          <OptionChips
            label="Тип движения"
            options={MOVEMENT_PATTERN_OPTIONS}
            value={draft.movementPattern}
            disabled={busy}
            onChange={(movementPattern) => {
              if (movementPattern !== null) setDraft((current) => ({ ...current, movementPattern }))
            }}
          />
          <div>
            <OptionChips
              label="Нагрузка"
              options={WEIGHT_MODE_OPTIONS}
              value={draft.weightMode}
              disabled={busy}
              onChange={(weightMode) => {
                if (weightMode !== null) setDraft((current) => ({ ...current, weightMode }))
              }}
            />
            <p className="mt-1.5 text-[10px] leading-relaxed text-[#6B7280]">
              {WEIGHT_MODE_OPTIONS.find((option) => option.value === draft.weightMode)?.hint}
            </p>
          </div>
          <FormError message={error} />
          <div className="flex gap-2">
            {exercises.length > 0 && (
              <SecondaryButton onClick={() => setCreatingChoice(false)} disabled={busy}>
                К списку
              </SecondaryButton>
            )}
            <PrimaryButton busy={busy} busyLabel="Создаём…" onClick={() => void createExercise()} className="flex-1">
              Создать и добавить
            </PrimaryButton>
          </div>
        </div>
      ) : (
        <div className="space-y-2.5">
          {exercises.length > 6 && (
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#6B7280]" />
              <input
                type="search"
                value={search}
                aria-label="Поиск упражнения"
                placeholder="Поиск"
                autoComplete="off"
                onChange={(event) => setSearch(event.target.value)}
                className="w-full rounded-xl border border-[#232832] bg-[#14171D] py-2.5 pl-9 pr-3 text-sm text-[#F3F4F6] placeholder-[#6B7280] focus:border-[#34D399]"
              />
            </div>
          )}
          <ul className="max-h-56 space-y-1.5 overflow-y-auto overscroll-contain">
            {visible.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => onPick(item.id)}
                  className="flex min-h-11 w-full items-center justify-between gap-3 rounded-xl border border-[#232832] bg-[#14171D] px-3 py-2 text-left transition-colors hover:border-[#34D399]/40"
                >
                  <span className="min-w-0 truncate text-sm text-[#F3F4F6]">{item.name}</span>
                  <span className="shrink-0 text-[11px] text-[#9CA3AF]">
                    {addedIds.has(item.id) ? <span className="text-[#34D399]">+ подход</span> : muscleGroupLabel(item.muscle_group)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {visible.length === 0 && <p className="text-xs text-[#9CA3AF]">Ничего не найдено.</p>}
          <AddButton wide onClick={startCreating}>
            Новое упражнение
          </AddButton>
        </div>
      )}
    </section>
  )
}
