import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Calendar,
  CalendarPlus,
  Check,
  Clock,
  Pencil,
  RotateCcw,
  Trash2,
  X,
} from 'lucide-react'
import type { TaskOut } from '../api/types'
import { triggerHaptic } from '../api/telegram'
import { cn } from '../lib/cn'
import { buildQuickDueIso, localDateIsoInTimeZone, formatTaskDueBadge } from '../lib/time'

interface TaskContextMenuProps {
  task: TaskOut | null
  onClose: () => void
  onToggleComplete: (task: TaskOut) => void
  onReschedule: (task: TaskOut, dueAtIso: string | null, label: string) => void
  onRename: (task: TaskOut, nextTitle: string) => Promise<void> | void
  onDelete: (task: TaskOut) => void
}

type SubPanel = 'none' | 'reschedule' | 'rename'

export function TaskContextMenu({
  task,
  onClose,
  onToggleComplete,
  onReschedule,
  onRename,
  onDelete,
}: TaskContextMenuProps) {
  const [subPanel, setSubPanel] = useState<SubPanel>('none')
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [customDate, setCustomDate] = useState('')
  const [renameValue, setRenameValue] = useState('')
  const [renameSaving, setRenameSaving] = useState(false)
  const [renameError, setRenameError] = useState<string | null>(null)
  const panelRef = useRef<HTMLDivElement>(null)

  // Reset internal state whenever a different task opens
  useEffect(() => {
    if (!task) return
    setSubPanel('none')
    setConfirmingDelete(false)
    setCustomDate(localDateIsoInTimeZone())
    setRenameValue(task.title)
    setRenameError(null)
  }, [task])

  // Close by Escape key (ref 1419652751)
  useEffect(() => {
    if (!task) return
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        if (confirmingDelete) {
          setConfirmingDelete(false)
        } else if (subPanel !== 'none') {
          setSubPanel('none')
        } else {
          onClose()
        }
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [task, confirmingDelete, subPanel, onClose])

  // Focus panel for keyboard accessibility
  useEffect(() => {
    if (!task) return
    panelRef.current?.focus()
  }, [task])

  const isDone = task?.status === 'done'
  const dueBadge = task ? formatTaskDueBadge(task.due_at) : null

  const handleRenameSubmit = async () => {
    if (!task) return
    const cleaned = renameValue.trim()
    if (!cleaned) {
      setRenameError('Название не может быть пустым')
      return
    }
    setRenameSaving(true)
    setRenameError(null)
    try {
      await onRename(task, cleaned)
      triggerHaptic('success')
      onClose()
    } catch (err) {
      setRenameError(err instanceof Error ? err.message : 'Не удалось переименовать')
    } finally {
      setRenameSaving(false)
    }
  }

  return (
    <AnimatePresence>
      {task && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Действия с задачей: ${task.title}`}
          className="fixed inset-0 z-50 flex items-end justify-center sm:items-center"
        >
          {/* Blurred & dimmed backdrop (ref 1419652751) */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#0D0F12]/75 backdrop-blur-md"
          />

          {/* Menu card */}
          <motion.div
            ref={panelRef}
            tabIndex={-1}
            initial={{ opacity: 0, y: 24, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 16, scale: 0.97 }}
            transition={{ type: 'spring', stiffness: 420, damping: 32 }}
            className="relative z-10 mx-3 mb-[calc(var(--nav-height)+env(safe-area-inset-bottom,0px)+12px)] w-full max-w-md rounded-3xl border border-[#232832] bg-[#14171D] p-4 text-[#F3F4F6] shadow-[0_24px_60px_rgba(0,0,0,0.65)] outline-none sm:mb-0"
          >
            {/* Header */}
            <div className="flex items-start justify-between gap-3 border-b border-[#232832] pb-3.5">
              <div className="min-w-0 flex-1">
                <h2 className="text-base font-semibold leading-snug text-[#F3F4F6] break-words">
                  {task.title}
                </h2>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-[#9CA3AF]">
                  {isDone ? (
                    <span className="inline-flex items-center gap-1 text-[#34D399]">
                      <Check className="h-3.5 w-3.5" />
                      Выполнена
                    </span>
                  ) : (
                    <span
                      className={cn(
                        'inline-flex items-center gap-1',
                        dueBadge?.isOverdue ? 'text-[#F87171]' : 'text-[#9CA3AF]',
                      )}
                    >
                      <Clock className="h-3.5 w-3.5" />
                      {dueBadge?.label}
                    </span>
                  )}
                </div>
              </div>
              <button
                type="button"
                aria-label="Закрыть меню"
                onClick={onClose}
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-[#232832] bg-[#0D0F12] text-[#9CA3AF] transition-colors hover:text-[#F3F4F6]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Primary actions */}
            <div className="mt-3.5 space-y-1.5">
              <button
                type="button"
                onClick={() => {
                  triggerHaptic('light')
                  onToggleComplete(task)
                  onClose()
                }}
                className="flex w-full items-center gap-3 rounded-2xl border border-[#232832] bg-[#0D0F12] px-3.5 py-3 text-left text-sm font-medium text-[#F3F4F6] transition-colors hover:border-[#34D399]/40 hover:bg-[#34D399]/8"
              >
                <span
                  className={cn(
                    'flex h-8 w-8 items-center justify-center rounded-xl',
                    isDone
                      ? 'bg-[#232832] text-[#F3F4F6]'
                      : 'bg-[#34D399]/15 text-[#34D399]',
                  )}
                >
                  {isDone ? (
                    <RotateCcw className="h-4 w-4" />
                  ) : (
                    <Check className="h-4 w-4" strokeWidth={2.4} />
                  )}
                </span>
                <span>{isDone ? 'Вернуть в активные' : 'Отметить выполненной'}</span>
              </button>

              {/* Reschedule toggle */}
              <button
                type="button"
                onClick={() => {
                  setConfirmingDelete(false)
                  setSubPanel((prev) => (prev === 'reschedule' ? 'none' : 'reschedule'))
                }}
                className={cn(
                  'flex w-full items-center gap-3 rounded-2xl border px-3.5 py-3 text-left text-sm font-medium transition-colors',
                  subPanel === 'reschedule'
                    ? 'border-[#34D399]/45 bg-[#34D399]/10 text-[#F3F4F6]'
                    : 'border-[#232832] bg-[#0D0F12] text-[#F3F4F6] hover:border-[#2E3543]',
                )}
              >
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#232832] text-[#9CA3AF]">
                  <CalendarPlus className="h-4 w-4" />
                </span>
                <span>Перенести срок</span>
              </button>

              {/* Inline reschedule options */}
              <AnimatePresence initial={false}>
                {subPanel === 'reschedule' && (
                  <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: 'auto' }}
                    exit={{ opacity: 0, height: 0 }}
                    transition={{ duration: 0.2 }}
                    className="overflow-hidden"
                  >
                    <div className="grid grid-cols-2 gap-2 rounded-2xl border border-[#232832] bg-[#0D0F12] p-2.5">
                      <QuickDueButton
                        label="На сегодня"
                        onClick={() => {
                          const iso = buildQuickDueIso('today')
                          onReschedule(task, iso, 'на сегодня')
                          onClose()
                        }}
                      />
                      <QuickDueButton
                        label="На завтра"
                        onClick={() => {
                          const iso = buildQuickDueIso('tomorrow')
                          onReschedule(task, iso, 'на завтра')
                          onClose()
                        }}
                      />
                      <QuickDueButton
                        label="Через 7 дней"
                        onClick={() => {
                          const iso = buildQuickDueIso('plus7')
                          onReschedule(task, iso, 'через 7 дней')
                          onClose()
                        }}
                      />
                      <QuickDueButton
                        label="В «Потом»"
                        onClick={() => {
                          onReschedule(task, null, 'в «Потом»')
                          onClose()
                        }}
                      />

                      <div className="col-span-2 mt-1 flex items-center gap-2 border-t border-[#232832] pt-2.5">
                        <label className="sr-only" htmlFor="reschedule-date-input">
                          Выбрать дату
                        </label>
                        <input
                          id="reschedule-date-input"
                          type="date"
                          value={customDate}
                          onChange={(e) => setCustomDate(e.target.value)}
                          className="num min-w-0 flex-1 rounded-xl border border-[#232832] bg-[#14171D] px-3 py-2 text-xs text-[#F3F4F6]"
                        />
                        <button
                          type="button"
                          disabled={!customDate}
                          onClick={() => {
                            const iso = buildQuickDueIso(`date:${customDate}`)
                            if (!iso) return
                            onReschedule(task, iso, `на ${customDate}`)
                            onClose()
                          }}
                          className="shrink-0 rounded-xl bg-[#34D399] px-3 py-2 text-xs font-semibold text-[#0D0F12] disabled:opacity-40"
                        >
                          Выбрать
                        </button>
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

              {/* Rename toggle */}
              <button
                type="button"
                onClick={() => {
                  setConfirmingDelete(false)
                  setSubPanel((prev) => (prev === 'rename' ? 'none' : 'rename'))
                }}
                className={cn(
                  'flex w-full items-center gap-3 rounded-2xl border px-3.5 py-3 text-left text-sm font-medium transition-colors',
                  subPanel === 'rename'
                    ? 'border-[#34D399]/45 bg-[#34D399]/10 text-[#F3F4F6]'
                    : 'border-[#232832] bg-[#0D0F12] text-[#F3F4F6] hover:border-[#2E3543]',
                )}
              >
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#232832] text-[#9CA3AF]">
                  <Pencil className="h-4 w-4" />
                </span>
                <span>Переименовать</span>
              </button>

              {/* Inline rename input */}
              <AnimatePresence initial={false}>
                {subPanel === 'rename' && (
                  <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: 'auto' }}
                    exit={{ opacity: 0, height: 0 }}
                    transition={{ duration: 0.2 }}
                    className="overflow-hidden"
                  >
                    <div className="rounded-2xl border border-[#232832] bg-[#0D0F12] p-2.5">
                      <input
                        type="text"
                        value={renameValue}
                        maxLength={512}
                        onChange={(e) => {
                          setRenameValue(e.target.value)
                          setRenameError(null)
                        }}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault()
                            void handleRenameSubmit()
                          }
                        }}
                        className="w-full rounded-xl border border-[#232832] bg-[#14171D] px-3 py-2 text-sm text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
                      />
                      {renameError && (
                        <p className="mt-1.5 text-xs text-[#F87171]">{renameError}</p>
                      )}
                      <div className="mt-2 flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setSubPanel('none')}
                          className="rounded-xl border border-[#232832] px-3 py-1.5 text-xs font-medium text-[#9CA3AF]"
                        >
                          Отмена
                        </button>
                        <button
                          type="button"
                          disabled={renameSaving}
                          onClick={() => void handleRenameSubmit()}
                          className="rounded-xl bg-[#34D399] px-3.5 py-1.5 text-xs font-semibold text-[#0D0F12] disabled:opacity-50"
                        >
                          {renameSaving ? 'Сохранение…' : 'Сохранить'}
                        </button>
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>

              {/* Delete trigger / inline confirmation (NO window.confirm!) */}
              <div className="pt-1.5">
                {!confirmingDelete ? (
                  <button
                    type="button"
                    onClick={() => {
                      setSubPanel('none')
                      setConfirmingDelete(true)
                    }}
                    className="flex w-full items-center gap-3 rounded-2xl border border-[#F87171]/25 bg-[#F87171]/8 px-3.5 py-3 text-left text-sm font-medium text-[#F87171] transition-colors hover:bg-[#F87171]/14"
                  >
                    <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#F87171]/15 text-[#F87171]">
                      <Trash2 className="h-4 w-4" />
                    </span>
                    <span>Удалить задачу</span>
                  </button>
                ) : (
                  <motion.div
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="rounded-2xl border border-[#F87171]/40 bg-[#F87171]/10 p-3.5"
                  >
                    <p className="text-sm font-semibold text-[#F3F4F6]">
                      Удалить эту задачу?
                    </p>
                    <p className="mt-0.5 text-xs text-[#9CA3AF]">
                      Действие можно будет отменить во всплывающей подсказке.
                    </p>
                    <div className="mt-3 flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          triggerHaptic('warning')
                          onDelete(task)
                          onClose()
                        }}
                        className="flex-1 rounded-xl bg-[#F87171] px-3 py-2 text-xs font-semibold text-[#0D0F12] transition-opacity hover:opacity-90"
                      >
                        Удалить
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmingDelete(false)}
                        className="flex-1 rounded-xl border border-[#232832] bg-[#14171D] px-3 py-2 text-xs font-medium text-[#F3F4F6]"
                      >
                        Отмена
                      </button>
                    </div>
                  </motion.div>
                )}
              </div>
            </div>

            <div className="mt-3 flex items-center justify-center gap-1.5 text-[11px] text-[#9CA3AF]/70">
              <Calendar className="h-3 w-3" />
              <span>Esc или клик вне меню — закрыть</span>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}

function QuickDueButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={() => {
        triggerHaptic('light')
        onClick()
      }}
      className="rounded-xl border border-[#232832] bg-[#14171D] px-3 py-2 text-xs font-medium text-[#F3F4F6] transition-colors hover:border-[#34D399]/45 hover:text-[#34D399]"
    >
      {label}
    </button>
  )
}
