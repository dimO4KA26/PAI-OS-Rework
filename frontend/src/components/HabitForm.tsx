import { useEffect, useRef, useState, type FormEvent } from 'react'
import { getReadableErrorMessage } from '../api/client'
import { useCreateHabitMutation } from '../api/queries'
import { triggerHaptic } from '../api/telegram'
import { useToast } from '../context/useToast'
import { HABIT_FIELDS, NAME_MAX_LENGTH, buildHabitPayload, emptyHabitDraft } from '../lib/progressForms'
import { FormError, PrimaryButton, SecondaryButton, TextAreaField, TextField } from './FormControls'

/** Compact «new habit» form: POST /api/v1/habits. */
export function HabitForm({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [draft, setDraft] = useState(emptyHabitDraft)
  const [error, setError] = useState<string | null>(null)
  const mutation = useCreateHabitMutation()
  const { showToast } = useToast()
  const formRef = useRef<HTMLFormElement>(null)

  useEffect(() => {
    // After the sheet has moved focus to its close button.
    const timer = window.setTimeout(() => {
      formRef.current?.querySelector<HTMLInputElement>(`#${HABIT_FIELDS.name}`)?.focus({ preventScroll: true })
    }, 80)
    return () => window.clearTimeout(timer)
  }, [])

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (mutation.isPending) return
    const result = buildHabitPayload(draft)
    if (!result.ok) {
      setError(result.error)
      triggerHaptic('error')
      if (result.field) document.getElementById(result.field)?.focus()
      return
    }
    setError(null)
    try {
      await mutation.mutateAsync(result.payload)
      triggerHaptic('success')
      showToast({ message: 'Привычка добавлена', variant: 'success' })
      onDone()
    } catch (cause) {
      setError(getReadableErrorMessage(cause))
      triggerHaptic('error')
    }
  }

  return (
    <form
      ref={formRef}
      onSubmit={(event) => void handleSubmit(event)}
      aria-label="Новая привычка"
      className="space-y-3 rounded-2xl border border-[#34D399]/25 bg-[#0D0F12] p-3.5"
    >
      <h3 className="text-sm font-semibold text-[#F3F4F6]">Новая привычка</h3>
      <TextField
        id={HABIT_FIELDS.name}
        label="Название"
        value={draft.name}
        maxLength={NAME_MAX_LENGTH}
        disabled={mutation.isPending}
        placeholder="Например: читать 20 минут"
        enterKeyHint="done"
        onChange={(name) => {
          setDraft((current) => ({ ...current, name }))
          setError(null)
        }}
      />
      <TextAreaField
        id={HABIT_FIELDS.description}
        label="Описание (необязательно)"
        value={draft.description}
        maxLength={2000}
        disabled={mutation.isPending}
        placeholder="Когда и как выполнять"
        onChange={(description) => setDraft((current) => ({ ...current, description }))}
      />
      <FormError message={error} />
      <div className="flex gap-2">
        <SecondaryButton onClick={onCancel} disabled={mutation.isPending}>
          Отмена
        </SecondaryButton>
        <PrimaryButton type="submit" busy={mutation.isPending} className="flex-1">
          Добавить привычку
        </PrimaryButton>
      </div>
    </form>
  )
}
