import { useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Check, AlertCircle } from 'lucide-react'
import { useToast } from '../context/useToast'
import { triggerHaptic } from '../api/telegram'

export function ToastBar() {
  const { toast, dismissToast, showToast } = useToast()
  const [runningAction, setRunningAction] = useState(false)

  const handleAction = async () => {
    if (!toast?.onAction || runningAction) return
    setRunningAction(true)
    triggerHaptic('light')
    try {
      await toast.onAction()
      dismissToast()
      showToast({
        message: 'Действие отменено',
        variant: 'success',
        durationMs: 2600,
      })
    } catch {
      triggerHaptic('error')
      dismissToast()
      showToast({
        message: 'Не удалось отменить действие на сервере',
        variant: 'error',
      })
    } finally {
      setRunningAction(false)
    }
  }

  return (
    <div
      aria-live="polite"
      aria-atomic="true"
      className="pointer-events-none fixed inset-x-0 z-50 flex justify-center px-4"
      style={{
        bottom: 'calc(var(--nav-height) + env(safe-area-inset-bottom, 0px) + 12px)',
      }}
    >
      <AnimatePresence mode="wait">
        {toast && (
          <motion.div
            key={toast.id}
            role="status"
            initial={{ opacity: 0, y: 18, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 12, scale: 0.96 }}
            transition={{ type: 'spring', stiffness: 460, damping: 32 }}
            className="pointer-events-auto flex w-full max-w-md items-center justify-between gap-3 rounded-2xl border border-[#232832] bg-[#181C24] px-4 py-3 text-sm text-[#F3F4F6] shadow-[0_12px_32px_rgba(0,0,0,0.55)]"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              {toast.variant === 'success' && (
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#34D399]/15 text-[#34D399]">
                  <Check className="h-3.5 w-3.5" strokeWidth={2.5} />
                </span>
              )}
              {toast.variant === 'error' && (
                <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#F87171]/15 text-[#F87171]">
                  <AlertCircle className="h-3.5 w-3.5" strokeWidth={2.2} />
                </span>
              )}
              <span className="truncate font-medium">{toast.message}</span>
            </div>

            {toast.actionLabel && toast.onAction && (
              <button
                type="button"
                disabled={runningAction}
                onClick={handleAction}
                className="shrink-0 rounded-xl px-2.5 py-1 text-sm font-semibold text-[#34D399] transition-colors hover:bg-[#34D399]/12 active:scale-[0.97] disabled:opacity-50"
              >
                {runningAction ? 'Отмена…' : toast.actionLabel}
              </button>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
