import { createContext, useContext } from 'react'

export interface ToastOptions {
  message: string
  variant?: 'default' | 'success' | 'error'
  actionLabel?: string
  onAction?: () => void | Promise<void>
  durationMs?: number
}

export interface ActiveToast extends ToastOptions {
  id: number
}

export interface ToastContextValue {
  toast: ActiveToast | null
  showToast: (options: ToastOptions) => void
  dismissToast: () => void
}

export const ToastContext = createContext<ToastContextValue | null>(null)

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext)
  if (!ctx) {
    throw new Error('useToast must be used inside ToastProvider')
  }
  return ctx
}
