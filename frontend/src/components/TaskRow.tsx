import { useCallback, useEffect, useRef, useState } from 'react'
import { motion, useReducedMotion } from 'framer-motion'
import { Check, MoreVertical } from 'lucide-react'
import type { TaskOut } from '../api/types'
import { triggerHaptic } from '../api/telegram'
import { cn } from '../lib/cn'
import { formatTaskDueBadge, formatTimeRu } from '../lib/time'

interface TaskRowProps {
  task: TaskOut
  onToggleComplete: (task: TaskOut) => void
  onOpenMenu: (task: TaskOut) => void
  disabled?: boolean
  /** Compact mode on Today screen shows time-only on the right; Plan mode shows full due label */
  variant?: 'today' | 'plan'
}

const LONG_PRESS_MS = 450
const MOVE_CANCEL_PX = 10
const FLASH_DURATION_MS = 460
const CLICK_FLASH_SUPPRESS_MS = 2000

/**
 * Interactive task row:
 * - 1-tap completion checkbox with soft emerald ~0.45s flash when completing (ref Strong 1502040981)
 * - Long press (~450ms) OR ⋮ button opens TaskContextMenu
 * - Right-aligned time/due in JetBrains Mono tabular-nums (soft #F87171 when overdue)
 */
export function TaskRow({
  task,
  onToggleComplete,
  onOpenMenu,
  disabled = false,
  variant = 'plan',
}: TaskRowProps) {
  const shouldReduceMotion = useReducedMotion()
  const [flashing, setFlashing] = useState(false)
  const prevStatusRef = useRef(task.status)
  const prevTaskIdRef = useRef(task.id)

  const timerRef = useRef<number | null>(null)
  const flashTimerRef = useRef<number | null>(null)
  const flashedOnClickAtRef = useRef<number>(0)
  const pointerStartRef = useRef<{ x: number; y: number } | null>(null)
  const longPressFiredRef = useRef(false)

  const clearFlashTimer = useCallback(() => {
    if (flashTimerRef.current !== null) {
      window.clearTimeout(flashTimerRef.current)
      flashTimerRef.current = null
    }
  }, [])

  const triggerFlash = useCallback(() => {
    clearFlashTimer()
    setFlashing(true)
    flashTimerRef.current = window.setTimeout(() => {
      setFlashing(false)
      flashTimerRef.current = null
    }, FLASH_DURATION_MS)
  }, [clearFlashTimer])

  const clearLongPressTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
    pointerStartRef.current = null
  }, [])

  // Trigger ~0.45s soft emerald flash when a task transitions to done (ref Strong 1502040981),
  // unless this completion was already flashed immediately on click in handleToggle.
  useEffect(() => {
    if (prevTaskIdRef.current !== task.id) {
      prevTaskIdRef.current = task.id
      prevStatusRef.current = task.status
      flashedOnClickAtRef.current = 0
      clearFlashTimer()
      setFlashing(false)
      return
    }

    if (prevStatusRef.current !== 'done' && task.status === 'done') {
      const flashedRecentlyOnClick =
        flashedOnClickAtRef.current > 0 &&
        Date.now() - flashedOnClickAtRef.current <= CLICK_FLASH_SUPPRESS_MS
      if (!flashedRecentlyOnClick) {
        triggerFlash()
      }
      flashedOnClickAtRef.current = 0
    }
    prevStatusRef.current = task.status
  }, [task.id, task.status, triggerFlash, clearFlashTimer])

  useEffect(() => {
    return () => {
      clearLongPressTimer()
      clearFlashTimer()
    }
  }, [clearLongPressTimer, clearFlashTimer])

  const handlePointerDown = (e: React.PointerEvent) => {
    if (disabled) return
    // Ignore right-click and non-primary button
    if (e.button !== 0) return
    longPressFiredRef.current = false
    pointerStartRef.current = { x: e.clientX, y: e.clientY }
    timerRef.current = window.setTimeout(() => {
      longPressFiredRef.current = true
      triggerHaptic('light')
      onOpenMenu(task)
      timerRef.current = null
    }, LONG_PRESS_MS)
  }

  const handlePointerMove = (e: React.PointerEvent) => {
    if (!pointerStartRef.current) return
    const dx = Math.abs(e.clientX - pointerStartRef.current.x)
    const dy = Math.abs(e.clientY - pointerStartRef.current.y)
    if (dx > MOVE_CANCEL_PX || dy > MOVE_CANCEL_PX) {
      clearLongPressTimer()
    }
  }

  const handleToggle = (e: React.MouseEvent) => {
    e.stopPropagation()
    if (longPressFiredRef.current) {
      longPressFiredRef.current = false
      return
    }
    if (disabled) return
    if (task.status !== 'done') {
      flashedOnClickAtRef.current = Date.now()
      triggerFlash()
      triggerHaptic('success')
    } else {
      triggerHaptic('light')
    }
    onToggleComplete(task)
  }

  const isDone = task.status === 'done'
  const dueBadge = formatTaskDueBadge(task.due_at)
  const rightTime =
    variant === 'today'
      ? formatTimeRu(task.due_at) || '—'
      : dueBadge.label

  return (
    <div
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={clearLongPressTimer}
      onPointerCancel={clearLongPressTimer}
      onPointerLeave={clearLongPressTimer}
      onContextMenu={(e) => {
        e.preventDefault()
        onOpenMenu(task)
      }}
      className="relative overflow-hidden rounded-2xl border border-[#232832] bg-[#14171D] transition-colors hover:border-[#2E3543]"
    >
      {/* Soft emerald ~0.45s flash on task completion (ref Strong 1502040981) */}
      {flashing && (
        <motion.div
          aria-hidden="true"
          initial={{ opacity: shouldReduceMotion ? 0 : 0.28 }}
          animate={{ opacity: 0 }}
          transition={{ duration: 0.45, ease: 'easeOut' }}
          className="pointer-events-none absolute inset-0 bg-[#34D399]/35"
        />
      )}

      <div className="flex items-center gap-3 px-3 py-2.5">
        {/* 1-tap completion button */}
        <button
          type="button"
          disabled={disabled}
          aria-label={isDone ? `Вернуть задачу «${task.title}»` : `Выполнить задачу «${task.title}»`}
          aria-pressed={isDone}
          onClick={handleToggle}
          className={cn(
            'flex h-7 w-7 shrink-0 items-center justify-center rounded-xl border transition-all active:scale-90 disabled:opacity-50',
            isDone
              ? 'border-[#34D399] bg-[#34D399] text-[#0D0F12]'
              : 'border-[#323947] bg-[#0D0F12] text-transparent hover:border-[#34D399]/70',
          )}
        >
          <motion.span
            initial={false}
            animate={{ scale: isDone ? 1 : 0.6, opacity: isDone ? 1 : 0 }}
            transition={{ type: 'spring', stiffness: 500, damping: 28 }}
          >
            <Check className="h-4 w-4" strokeWidth={3} />
          </motion.span>
        </button>

        {/* Title */}
        <div className="min-w-0 flex-1 select-none py-0.5">
          <p
            className={cn(
              'text-sm font-medium leading-snug break-words transition-colors',
              isDone ? 'text-[#9CA3AF] line-through' : 'text-[#F3F4F6]',
            )}
          >
            {task.title}
          </p>
          {variant === 'plan' && task.description && (
            <p className="mt-0.5 line-clamp-1 text-xs text-[#9CA3AF]">{task.description}</p>
          )}
        </div>

        {/* Right-aligned time / due badge strictly in JetBrains Mono */}
        {rightTime && (
          <span
            className={cn(
              'num shrink-0 text-xs',
              isDone
                ? 'text-[#9CA3AF]/60'
                : dueBadge.isOverdue
                  ? 'font-medium text-[#F87171]'
                  : 'text-[#9CA3AF]',
            )}
          >
            {rightTime}
          </span>
        )}

        {/* ⋮ menu trigger */}
        <button
          type="button"
          disabled={disabled}
          aria-label={`Меню действий для «${task.title}»`}
          onClick={(e) => {
            e.stopPropagation()
            triggerHaptic('selection')
            onOpenMenu(task)
          }}
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl text-[#9CA3AF] transition-colors hover:bg-[#232832]/70 hover:text-[#F3F4F6] active:scale-95"
        >
          <MoreVertical className="h-4 w-4" />
        </button>
      </div>
    </div>
  )
}
