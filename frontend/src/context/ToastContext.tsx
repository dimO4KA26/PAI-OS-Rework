import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { ToastContext, type ActiveToast, type ToastOptions } from './useToast'

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<ActiveToast | null>(null)
  const timerRef = useRef<number | null>(null)
  const idRef = useRef(0)

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const dismissToast = useCallback(() => {
    clearTimer()
    setToast(null)
  }, [clearTimer])

  const showToast = useCallback(
    (options: ToastOptions) => {
      clearTimer()
      idRef.current += 1
      const nextToast: ActiveToast = {
        variant: 'default',
        durationMs: options.onAction ? 5500 : 3400,
        ...options,
        id: idRef.current,
      }
      setToast(nextToast)
      timerRef.current = window.setTimeout(() => {
        setToast((current) => (current?.id === nextToast.id ? null : current))
        timerRef.current = null
      }, nextToast.durationMs)
    },
    [clearTimer],
  )

  useEffect(() => {
    return () => clearTimer()
  }, [clearTimer])

  const value = useMemo(
    () => ({ toast, showToast, dismissToast }),
    [toast, showToast, dismissToast],
  )

  return <ToastContext.Provider value={value}>{children}</ToastContext.Provider>
}
