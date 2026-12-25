import { describe, expect, it } from 'vitest'
import {
  HABIT_FIELDS,
  WORKOUT_FIELDS,
  addExerciseBlock,
  addSetToBlock,
  buildExercisePayload,
  buildHabitPayload,
  buildWorkoutPayload,
  countDraftSets,
  emptyExerciseDraft,
  emptyWorkoutDraft,
  insertBlock,
  isValidIsoDate,
  isWorkoutDraftDirty,
  parseDecimal,
  parseWholeNumber,
  removeBlock,
  removeSetFromBlock,
  setFieldId,
  suggestMovementPattern,
  updateSetInBlock,
  type WorkoutDraft,
} from '../lib/progressForms'

const TODAY = '2026-12-25'
const EXERCISES = [
  { id: 7, name: 'Жим лёжа' },
  { id: 9, name: 'Подтягивания' },
]

/** Draft with one bench block; `sets` are [reps, weight, rir] strings. */
function draftWithSets(sets: Array<[string, string, string]>, exerciseId = 7): WorkoutDraft {
  let draft = addExerciseBlock(emptyWorkoutDraft(TODAY), exerciseId)
  const blockId = draft.blocks[0].id
  for (let index = 1; index < sets.length; index += 1) draft = addSetToBlock(draft, blockId)
  sets.forEach(([reps, weightKg, rir], index) => {
    draft = updateSetInBlock(draft, blockId, draft.blocks[0].sets[index].id, { reps, weightKg, rir })
  })
  return draft
}

describe('number and date parsing', () => {
  it('accepts a dot or a comma and rejects garbage', () => {
    expect(parseDecimal('72.5')).toBe(72.5)
    expect(parseDecimal(' 72,5 ')).toBe(72.5)
    expect(parseDecimal('0')).toBe(0)
    expect(parseDecimal('-1')).toBeNull()
    expect(parseDecimal('1e3')).toBeNull()
    expect(parseDecimal('abc')).toBeNull()
    expect(parseWholeNumber('12')).toBe(12)
    expect(parseWholeNumber('12.5')).toBeNull()
    expect(parseWholeNumber('')).toBeNull()
  })

  it('checks that a date really exists', () => {
    expect(isValidIsoDate('2026-12-25')).toBe(true)
    expect(isValidIsoDate('2026-02-30')).toBe(false)
    expect(isValidIsoDate('25.12.2026')).toBe(false)
    expect(isValidIsoDate('')).toBe(false)
  })
})

describe('buildHabitPayload', () => {
  it('requires a name', () => {
    expect(buildHabitPayload({ name: '   ', description: 'x' })).toEqual({
      ok: false,
      error: 'Введите название привычки',
      field: HABIT_FIELDS.name,
    })
    expect(buildHabitPayload({ name: 'я'.repeat(257), description: '' }).ok).toBe(false)
  })

  it('trims the name and sends an empty description as null', () => {
    expect(buildHabitPayload({ name: '  Читать 20 минут ', description: '  ' })).toEqual({
      ok: true,
      payload: { name: 'Читать 20 минут', description: null },
    })
    expect(buildHabitPayload({ name: 'Вода', description: ' 2 литра ' })).toEqual({
      ok: true,
      payload: { name: 'Вода', description: '2 литра' },
    })
  })
})

describe('buildExercisePayload', () => {
  it('builds the exact ExerciseCreate body', () => {
    expect(
      buildExercisePayload({ name: ' Тяга в наклоне ', weightMode: 'external', muscleGroup: 'back', movementPattern: 'pull' }),
    ).toEqual({
      ok: true,
      payload: { name: 'Тяга в наклоне', weight_mode: 'external', muscle_group: 'back', movement_pattern: 'pull' },
    })
  })

  it('rejects an empty name and a duplicate (case-insensitive)', () => {
    expect(buildExercisePayload(emptyExerciseDraft()).ok).toBe(false)
    const duplicate = buildExercisePayload({ ...emptyExerciseDraft(), name: 'жим лёжа' }, ['Жим лёжа'])
    expect(duplicate).toMatchObject({ ok: false, error: 'Упражнение «жим лёжа» уже есть в списке' })
  })

  it('suggests a movement for the muscle group', () => {
    expect(suggestMovementPattern('chest', 'pull')).toBe('push')
    expect(suggestMovementPattern('back', 'push')).toBe('pull')
    expect(suggestMovementPattern('legs', 'push')).toBe('legs')
    expect(suggestMovementPattern('arms', 'push')).toBe('push')
    expect(suggestMovementPattern('arms', 'legs')).toBe('pull')
  })
})

describe('workout draft editing', () => {
  it('copies the previous set, reuses an existing exercise and drops an empty block', () => {
    let draft = draftWithSets([['8', '60', '2']])
    const block = draft.blocks[0]
    draft = addSetToBlock(draft, block.id)
    expect(draft.blocks[0].sets[1]).toMatchObject({ reps: '8', weightKg: '60', rir: '2' })
    expect(draft.blocks[0].sets[1].id).not.toBe(draft.blocks[0].sets[0].id)

    draft = addExerciseBlock(draft, 7)
    expect(draft.blocks).toHaveLength(1)
    expect(countDraftSets(draft)).toBe(3)

    draft = addExerciseBlock(draft, 9)
    expect(draft.blocks.map((item) => item.exerciseId)).toEqual([7, 9])
    draft = removeSetFromBlock(draft, draft.blocks[1].id, draft.blocks[1].sets[0].id)
    expect(draft.blocks.map((item) => item.exerciseId)).toEqual([7])
  })

  it('restores a removed exercise at its place only once', () => {
    let draft = addExerciseBlock(addExerciseBlock(emptyWorkoutDraft(TODAY), 7), 9)
    const first = draft.blocks[0]
    draft = removeBlock(draft, first.id)
    expect(draft.blocks.map((item) => item.exerciseId)).toEqual([9])
    draft = insertBlock(draft, first, 0)
    expect(draft.blocks.map((item) => item.exerciseId)).toEqual([7, 9])
    expect(insertBlock(draft, first, 0)).toBe(draft)
  })

  it('knows when there is something to lose', () => {
    const blank = emptyWorkoutDraft(TODAY)
    expect(isWorkoutDraftDirty(blank, TODAY)).toBe(false)
    expect(isWorkoutDraftDirty({ ...blank, notes: 'плечо' }, TODAY)).toBe(true)
    expect(isWorkoutDraftDirty({ ...blank, sleepQuality: 4 }, TODAY)).toBe(true)
    expect(isWorkoutDraftDirty(addExerciseBlock(blank, 7), TODAY)).toBe(true)
  })
})

describe('buildWorkoutPayload', () => {
  it('builds the exact SessionCreate body', () => {
    let draft = draftWithSets([
      ['8', '62,5', '2'],
      ['6', '65', ''],
    ])
    draft = addExerciseBlock(draft, 9)
    draft = updateSetInBlock(draft, draft.blocks[1].id, draft.blocks[1].sets[0].id, { reps: '10' })
    draft = { ...draft, durationMinutes: '75', bodyWeightKg: '78,4', sleepHours: '7.5', sleepQuality: 4, notes: '  плечо ок ' }

    expect(buildWorkoutPayload(draft, EXERCISES)).toEqual({
      ok: true,
      payload: {
        date: TODAY,
        duration_seconds: 4500,
        body_weight_kg: 78.4,
        sleep_hours: 7.5,
        sleep_quality: 4,
        notes: 'плечо ок',
        sets: [
          { exercise_id: 7, reps: 8, added_weight_kg: 62.5, rir: 2 },
          { exercise_id: 7, reps: 6, added_weight_kg: 65, rir: null },
          { exercise_id: 9, reps: 10, added_weight_kg: 0, rir: null },
        ],
      },
    })
  })

  it('sends empty optional fields as null', () => {
    const result = buildWorkoutPayload(draftWithSets([['12', '', '']]), EXERCISES)
    expect(result).toMatchObject({
      ok: true,
      payload: { duration_seconds: null, body_weight_kg: null, sleep_hours: null, sleep_quality: null, notes: null },
    })
  })

  it('requires a date and at least one set', () => {
    expect(buildWorkoutPayload({ ...draftWithSets([['8', '', '']]), date: '' }, EXERCISES)).toMatchObject({
      ok: false,
      field: WORKOUT_FIELDS.date,
    })
    expect(buildWorkoutPayload(emptyWorkoutDraft(TODAY), EXERCISES)).toMatchObject({
      ok: false,
      field: WORKOUT_FIELDS.addExercise,
    })
  })

  it('validates the optional numbers against the backend limits', () => {
    const base = draftWithSets([['8', '', '']])
    const fieldOf = (patch: Partial<WorkoutDraft>) => {
      const result = buildWorkoutPayload({ ...base, ...patch }, EXERCISES)
      return result.ok ? null : result.field
    }
    expect(fieldOf({ durationMinutes: '0' })).toBe(WORKOUT_FIELDS.duration)
    expect(fieldOf({ durationMinutes: '1,5' })).toBe(WORKOUT_FIELDS.duration)
    expect(fieldOf({ bodyWeightKg: '0' })).toBe(WORKOUT_FIELDS.bodyWeight)
    expect(fieldOf({ sleepHours: '25' })).toBe(WORKOUT_FIELDS.sleepHours)
    expect(fieldOf({ sleepHours: '0' })).toBeNull()
    expect(buildWorkoutPayload({ ...base, sleepQuality: 6 }, EXERCISES).ok).toBe(false)
  })

  it('points at the exact broken set', () => {
    const noReps = draftWithSets([
      ['8', '60', '2'],
      ['', '60', '2'],
    ])
    expect(buildWorkoutPayload(noReps, EXERCISES)).toEqual({
      ok: false,
      error: '«Жим лёжа», подход 2: повторы — целое число от 1 до 1000',
      field: setFieldId(noReps.blocks[0].sets[1].id, 'reps'),
    })

    const badRir = draftWithSets([['8', '60', '11']])
    expect(buildWorkoutPayload(badRir, EXERCISES)).toMatchObject({
      ok: false,
      field: setFieldId(badRir.blocks[0].sets[0].id, 'rir'),
    })

    const badWeight = draftWithSets([['8', '-5', '']])
    expect(buildWorkoutPayload(badWeight, EXERCISES)).toMatchObject({
      ok: false,
      field: setFieldId(badWeight.blocks[0].sets[0].id, 'weight'),
    })
    expect(buildWorkoutPayload(draftWithSets([['8', '', '1,5']]), EXERCISES)).toMatchObject({
      ok: true,
      payload: { sets: [{ rir: 1.5 }] },
    })
  })

  it('refuses an exercise that is no longer in the directory', () => {
    expect(buildWorkoutPayload(draftWithSets([['8', '', '']], 404), EXERCISES).ok).toBe(false)
  })
})
