import type {
  ExerciseCreateInput,
  HabitCreateInput,
  MovementPattern,
  MuscleGroup,
  WeightMode,
  WorkoutSessionCreateInput,
  WorkoutSetInput,
} from '../api/types'

/**
 * Pure validation and payload builders for the «Прогресс» create forms.
 * The limits mirror backend/app/api/habits.py and backend/app/api/workouts.py;
 * the server stays authoritative.
 */

export type FormResult<T> =
  | { ok: true; payload: T }
  /** `field` is the id of the input that should receive focus. */
  | { ok: false; error: string; field: string | null }

export const NAME_MAX_LENGTH = 256
const MAX_DURATION_MINUTES = 24 * 60
const MAX_BODY_WEIGHT_KG = 500
const MAX_SET_WEIGHT_KG = 1000
const MAX_REPS = 1000

function fail(error: string, field: string | null = null): { ok: false; error: string; field: string | null } {
  return { ok: false, error, field }
}

/** Parses "72.5" or "72,5". Returns null for anything that is not a plain non-negative number. */
export function parseDecimal(raw: string): number | null {
  const cleaned = raw.trim().replace(',', '.')
  if (!/^\d+(\.\d+)?$/.test(cleaned)) return null
  const value = Number(cleaned)
  return Number.isFinite(value) ? value : null
}

/** Parses a whole non-negative number; "12.5" and "abc" are rejected. */
export function parseWholeNumber(raw: string): number | null {
  const cleaned = raw.trim()
  if (!/^\d+$/.test(cleaned)) return null
  const value = Number(cleaned)
  return Number.isSafeInteger(value) ? value : null
}

export function isValidIsoDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (!match) return false
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])]
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
}

// --- habits --------------------------------------------------------------

export interface HabitDraft {
  name: string
  description: string
}

export const HABIT_FIELDS = { name: 'habit-name', description: 'habit-description' } as const

export function emptyHabitDraft(): HabitDraft {
  return { name: '', description: '' }
}

export function buildHabitPayload(draft: HabitDraft): FormResult<HabitCreateInput> {
  const name = draft.name.trim()
  if (!name) return fail('Введите название привычки', HABIT_FIELDS.name)
  if (name.length > NAME_MAX_LENGTH) {
    return fail(`Название не длиннее ${NAME_MAX_LENGTH} символов`, HABIT_FIELDS.name)
  }
  const description = draft.description.trim()
  return { ok: true, payload: { name, description: description || null } }
}

// --- exercises -----------------------------------------------------------

export const WEIGHT_MODE_OPTIONS: ReadonlyArray<{ value: WeightMode; label: string; hint: string }> = [
  { value: 'external', label: 'Снаряд', hint: 'Штанга, гантели, тренажёр' },
  { value: 'bodyweight', label: 'Свой вес', hint: 'Отжимания, подтягивания' },
  { value: 'weighted', label: 'Свой вес + груз', hint: 'Пояс или жилет с весом' },
  { value: 'assisted', label: 'С поддержкой', hint: 'Гравитрон, резина' },
]

export const MUSCLE_GROUP_OPTIONS: ReadonlyArray<{ value: MuscleGroup; label: string }> = [
  { value: 'chest', label: 'Грудь' },
  { value: 'back', label: 'Спина' },
  { value: 'shoulders', label: 'Плечи' },
  { value: 'arms', label: 'Руки' },
  { value: 'legs', label: 'Ноги' },
  { value: 'core', label: 'Кор' },
]

export const MOVEMENT_PATTERN_OPTIONS: ReadonlyArray<{ value: MovementPattern; label: string }> = [
  { value: 'push', label: 'Жим' },
  { value: 'pull', label: 'Тяга' },
  { value: 'legs', label: 'Ноги' },
  { value: 'core', label: 'Кор' },
]

export function muscleGroupLabel(value: string | null | undefined): string {
  return MUSCLE_GROUP_OPTIONS.find((option) => option.value === value)?.label ?? ''
}

/** Label of the weight input: the backend field is always `added_weight_kg`. */
export function weightFieldLabel(weightMode: string | null | undefined): string {
  if (weightMode === 'external') return 'Вес, кг'
  if (weightMode === 'assisted') return 'Помощь, кг'
  return 'Доп. вес, кг'
}

/** The obvious movement for a muscle group; arms can push or pull, so they keep the current choice. */
export function suggestMovementPattern(muscleGroup: MuscleGroup, current: MovementPattern): MovementPattern {
  if (muscleGroup === 'chest' || muscleGroup === 'shoulders') return 'push'
  if (muscleGroup === 'back') return 'pull'
  if (muscleGroup === 'legs') return 'legs'
  if (muscleGroup === 'core') return 'core'
  return current === 'push' || current === 'pull' ? current : 'pull'
}

export interface ExerciseDraft {
  name: string
  weightMode: WeightMode
  muscleGroup: MuscleGroup
  movementPattern: MovementPattern
}

export const EXERCISE_NAME_FIELD = 'exercise-name'

export function emptyExerciseDraft(): ExerciseDraft {
  return { name: '', weightMode: 'external', muscleGroup: 'chest', movementPattern: 'push' }
}

export function buildExercisePayload(
  draft: ExerciseDraft,
  existingNames: ReadonlyArray<string> = [],
): FormResult<ExerciseCreateInput> {
  const name = draft.name.trim()
  if (!name) return fail('Введите название упражнения', EXERCISE_NAME_FIELD)
  if (name.length > NAME_MAX_LENGTH) {
    return fail(`Название не длиннее ${NAME_MAX_LENGTH} символов`, EXERCISE_NAME_FIELD)
  }
  const lowered = name.toLowerCase()
  if (existingNames.some((item) => item.trim().toLowerCase() === lowered)) {
    return fail(`Упражнение «${name}» уже есть в списке`, EXERCISE_NAME_FIELD)
  }
  if (!WEIGHT_MODE_OPTIONS.some((option) => option.value === draft.weightMode)) return fail('Выберите тип нагрузки')
  if (!MUSCLE_GROUP_OPTIONS.some((option) => option.value === draft.muscleGroup)) return fail('Выберите группу мышц')
  if (!MOVEMENT_PATTERN_OPTIONS.some((option) => option.value === draft.movementPattern)) return fail('Выберите тип движения')
  return {
    ok: true,
    payload: {
      name,
      weight_mode: draft.weightMode,
      muscle_group: draft.muscleGroup,
      movement_pattern: draft.movementPattern,
    },
  }
}

// --- workout sessions ----------------------------------------------------

export interface WorkoutSetDraft {
  id: string
  reps: string
  weightKg: string
  rir: string
}

export interface WorkoutBlockDraft {
  id: string
  exerciseId: number
  sets: WorkoutSetDraft[]
}

export interface WorkoutDraft {
  date: string
  durationMinutes: string
  bodyWeightKg: string
  sleepHours: string
  /** null = not rated; otherwise 1–5. */
  sleepQuality: number | null
  notes: string
  blocks: WorkoutBlockDraft[]
}

export const WORKOUT_FIELDS = {
  date: 'workout-date',
  duration: 'workout-duration',
  bodyWeight: 'workout-body-weight',
  sleepHours: 'workout-sleep-hours',
  notes: 'workout-notes',
  addExercise: 'workout-add-exercise',
} as const

export function setFieldId(setId: string, field: 'reps' | 'weight' | 'rir'): string {
  return `workout-set-${setId}-${field}`
}

let draftIdCounter = 0
function nextDraftId(prefix: string): string {
  draftIdCounter += 1
  return `${prefix}${draftIdCounter}`
}

export function emptyWorkoutDraft(today: string): WorkoutDraft {
  return {
    date: today,
    durationMinutes: '',
    bodyWeightKg: '',
    sleepHours: '',
    sleepQuality: null,
    notes: '',
    blocks: [],
  }
}

/** A new set starts as a copy of the previous one: working sets usually repeat. */
export function newSetDraft(previous?: WorkoutSetDraft): WorkoutSetDraft {
  return {
    id: nextDraftId('s'),
    reps: previous?.reps ?? '',
    weightKg: previous?.weightKg ?? '',
    rir: previous?.rir ?? '',
  }
}

export function addSetToBlock(draft: WorkoutDraft, blockId: string): WorkoutDraft {
  return {
    ...draft,
    blocks: draft.blocks.map((block) =>
      block.id === blockId
        ? { ...block, sets: [...block.sets, newSetDraft(block.sets[block.sets.length - 1])] }
        : block,
    ),
  }
}

/** Picking an exercise that is already in the workout adds one more set to it. */
export function addExerciseBlock(draft: WorkoutDraft, exerciseId: number): WorkoutDraft {
  const existing = draft.blocks.find((block) => block.exerciseId === exerciseId)
  if (existing) return addSetToBlock(draft, existing.id)
  return {
    ...draft,
    blocks: [...draft.blocks, { id: nextDraftId('b'), exerciseId, sets: [newSetDraft()] }],
  }
}

export function updateSetInBlock(
  draft: WorkoutDraft,
  blockId: string,
  setId: string,
  patch: Partial<Omit<WorkoutSetDraft, 'id'>>,
): WorkoutDraft {
  return {
    ...draft,
    blocks: draft.blocks.map((block) =>
      block.id === blockId
        ? { ...block, sets: block.sets.map((set) => (set.id === setId ? { ...set, ...patch } : set)) }
        : block,
    ),
  }
}

/** Removing the last set of an exercise removes the exercise from the workout. */
export function removeSetFromBlock(draft: WorkoutDraft, blockId: string, setId: string): WorkoutDraft {
  return {
    ...draft,
    blocks: draft.blocks
      .map((block) =>
        block.id === blockId ? { ...block, sets: block.sets.filter((set) => set.id !== setId) } : block,
      )
      .filter((block) => block.sets.length > 0),
  }
}

export function removeBlock(draft: WorkoutDraft, blockId: string): WorkoutDraft {
  return { ...draft, blocks: draft.blocks.filter((block) => block.id !== blockId) }
}

/** Puts a removed exercise back (undo); does nothing if it is already there. */
export function insertBlock(draft: WorkoutDraft, block: WorkoutBlockDraft, index: number): WorkoutDraft {
  if (draft.blocks.some((item) => item.id === block.id)) return draft
  const blocks = [...draft.blocks]
  blocks.splice(Math.max(0, Math.min(index, blocks.length)), 0, block)
  return { ...draft, blocks }
}

export function countDraftSets(draft: WorkoutDraft): number {
  return draft.blocks.reduce((total, block) => total + block.sets.length, 0)
}

/** True when closing the form would lose something the user typed. */
export function isWorkoutDraftDirty(draft: WorkoutDraft, today: string): boolean {
  return (
    draft.blocks.length > 0 ||
    draft.date !== today ||
    draft.sleepQuality !== null ||
    [draft.durationMinutes, draft.bodyWeightKg, draft.sleepHours, draft.notes].some((value) => value.trim() !== '')
  )
}

export interface ExerciseLookup {
  id: number
  name: string
}

export function buildWorkoutPayload(
  draft: WorkoutDraft,
  exercises: ReadonlyArray<ExerciseLookup>,
): FormResult<WorkoutSessionCreateInput> {
  if (!isValidIsoDate(draft.date)) return fail('Укажите дату тренировки', WORKOUT_FIELDS.date)

  let durationSeconds: number | null = null
  if (draft.durationMinutes.trim()) {
    const minutes = parseWholeNumber(draft.durationMinutes)
    if (minutes === null || minutes < 1 || minutes > MAX_DURATION_MINUTES) {
      return fail(`Длительность — целое число минут от 1 до ${MAX_DURATION_MINUTES}`, WORKOUT_FIELDS.duration)
    }
    durationSeconds = minutes * 60
  }

  let bodyWeightKg: number | null = null
  if (draft.bodyWeightKg.trim()) {
    bodyWeightKg = parseDecimal(draft.bodyWeightKg)
    if (bodyWeightKg === null || bodyWeightKg <= 0 || bodyWeightKg > MAX_BODY_WEIGHT_KG) {
      return fail(`Вес тела — число больше 0 и не больше ${MAX_BODY_WEIGHT_KG} кг`, WORKOUT_FIELDS.bodyWeight)
    }
  }

  let sleepHours: number | null = null
  if (draft.sleepHours.trim()) {
    sleepHours = parseDecimal(draft.sleepHours)
    if (sleepHours === null || sleepHours > 24) {
      return fail('Сон — число от 0 до 24 часов', WORKOUT_FIELDS.sleepHours)
    }
  }

  const sleepQuality = draft.sleepQuality
  if (sleepQuality !== null && (!Number.isInteger(sleepQuality) || sleepQuality < 1 || sleepQuality > 5)) {
    return fail('Качество сна — оценка от 1 до 5')
  }

  if (countDraftSets(draft) === 0) {
    return fail('Добавьте хотя бы одно упражнение с подходом', WORKOUT_FIELDS.addExercise)
  }

  const names = new Map(exercises.map((exercise) => [exercise.id, exercise.name]))
  const sets: WorkoutSetInput[] = []
  for (const block of draft.blocks) {
    const name = names.get(block.exerciseId)
    if (name === undefined) {
      return fail('Упражнение больше не найдено в списке. Удалите его из тренировки и выберите заново')
    }
    for (const [index, set] of block.sets.entries()) {
      const where = `«${name}», подход ${index + 1}`

      const reps = parseWholeNumber(set.reps)
      if (reps === null || reps < 1 || reps > MAX_REPS) {
        return fail(`${where}: повторы — целое число от 1 до ${MAX_REPS}`, setFieldId(set.id, 'reps'))
      }

      let weight = 0
      if (set.weightKg.trim()) {
        const parsed = parseDecimal(set.weightKg)
        if (parsed === null || parsed > MAX_SET_WEIGHT_KG) {
          return fail(`${where}: вес — число от 0 до ${MAX_SET_WEIGHT_KG} кг`, setFieldId(set.id, 'weight'))
        }
        weight = parsed
      }

      let rir: number | null = null
      if (set.rir.trim()) {
        rir = parseDecimal(set.rir)
        if (rir === null || rir > 10) {
          return fail(`${where}: RIR — число от 0 до 10`, setFieldId(set.id, 'rir'))
        }
      }

      sets.push({ exercise_id: block.exerciseId, reps, added_weight_kg: weight, rir })
    }
  }

  const notes = draft.notes.trim()
  return {
    ok: true,
    payload: {
      date: draft.date,
      duration_seconds: durationSeconds,
      body_weight_kg: bodyWeightKg,
      sleep_hours: sleepHours,
      sleep_quality: sleepQuality,
      notes: notes || null,
      sets,
    },
  }
}
