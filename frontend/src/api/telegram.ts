import type { TelegramWebApp } from '../types/telegram'

function extractInitDataFromHash(hash: string): string {
  if (!hash) return ''
  const cleaned = hash.startsWith('#') ? hash.slice(1) : hash
  if (!cleaned) return ''
  try {
    const params = new URLSearchParams(cleaned)
    const raw = params.get('tgWebAppData')
    if (!raw) return ''
    const trimmed = raw.trim()
    return trimmed.startsWith('?') ? trimmed.slice(1) : trimmed
  } catch {
    return ''
  }
}

/**
 * Single source of truth for reading the raw signed Telegram Mini App initData string.
 * Never fabricates or signs initData on the client.
 */
export function getInitDataRaw(): string {
  if (typeof window === 'undefined') return ''

  const fromWebApp = window.Telegram?.WebApp?.initData
  if (typeof fromWebApp === 'string' && fromWebApp.trim().length > 0) {
    const trimmed = fromWebApp.trim()
    return trimmed.startsWith('?') ? trimmed.slice(1) : trimmed
  }

  if (typeof window.location?.hash === 'string') {
    return extractInitDataFromHash(window.location.hash)
  }

  return ''
}

export function isInsideTelegramWebApp(): boolean {
  if (typeof window === 'undefined') return false
  const tg = window.Telegram?.WebApp
  if (tg?.initData && tg.initData.trim().length > 0) return true
  if (tg?.initDataUnsafe?.user?.id) return true
  if (typeof window.location?.hash === 'string' && window.location.hash.includes('tgWebAppData=')) {
    return true
  }
  return false
}

export function getTelegramWebApp(): TelegramWebApp | null {
  if (typeof window === 'undefined') return null
  return window.Telegram?.WebApp ?? null
}

export function initTelegramWebApp(): void {
  const tg = getTelegramWebApp()
  if (!tg) return
  try {
    tg.ready?.()
    tg.expand?.()
    tg.setHeaderColor?.('#0D0F12')
    tg.setBackgroundColor?.('#0D0F12')
  } catch {
    // Safe no-op when running in restricted webviews
  }
}

export function triggerHaptic(
  kind: 'selection' | 'light' | 'success' | 'warning' | 'error',
): void {
  const feedback = getTelegramWebApp()?.HapticFeedback
  if (!feedback) return
  try {
    if (kind === 'selection') {
      feedback.selectionChanged?.()
    } else if (kind === 'light') {
      feedback.impactOccurred?.('light')
    } else {
      feedback.notificationOccurred?.(kind)
    }
  } catch {
    // Haptics are optional
  }
}
