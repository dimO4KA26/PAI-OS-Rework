import { AlertTriangle, Lock, RefreshCw, ShieldAlert } from 'lucide-react'
import { isApiError } from '../api/client'
import { triggerHaptic } from '../api/telegram'
import { cn } from '../lib/cn'

interface ErrorStateProps {
  error: unknown
  onRetry: () => void
  isRetrying?: boolean
  title?: string
  compact?: boolean
  className?: string
}

function getErrorPresentation(error: unknown, customTitle?: string) {
  const apiErr = isApiError(error) ? error : null

  if (apiErr?.code === 'MISSING_INIT_DATA') {
    return {
      title: customTitle ?? 'Требуется Telegram Mini App',
      description:
        'Приложение читает данные владельца через подписанный Telegram initData. Откройте его из меню вашего Telegram-бота.',
      icon: Lock,
      tone: 'muted' as const,
    }
  }

  if (apiErr?.code === 'UNAUTHORIZED') {
    return {
      title: customTitle ?? 'Сессия не подтверждена',
      description:
        'Сервер отклонил Telegram initData (код 401). Закройте мини-приложение и откройте его заново из бота.',
      icon: ShieldAlert,
      tone: 'overdue' as const,
    }
  }

  if (apiErr?.code === 'FORBIDDEN') {
    return {
      title: customTitle ?? 'Доступ только для владельца',
      description:
        'Ваш Telegram-аккаунт не совпадает с OWNER_TELEGRAM_ID на сервере (код 403).',
      icon: ShieldAlert,
      tone: 'overdue' as const,
    }
  }

  if (apiErr?.code === 'NETWORK_ERROR') {
    return {
      title: customTitle ?? 'Нет связи с сервером',
      description:
        'Backend API не ответил. Убедитесь, что сервер запущен и доступен, затем нажмите «Повторить».',
      icon: AlertTriangle,
      tone: 'overdue' as const,
    }
  }

  const detail =
    apiErr?.detail || (error instanceof Error ? error.message : 'Неизвестная ошибка запроса')

  return {
    title: customTitle ?? 'Не удалось загрузить данные',
    description: detail,
    icon: AlertTriangle,
    tone: 'overdue' as const,
  }
}

export function ErrorState({
  error,
  onRetry,
  isRetrying = false,
  title,
  compact = false,
  className,
}: ErrorStateProps) {
  const presentation = getErrorPresentation(error, title)
  const Icon = presentation.icon

  return (
    <div
      role="alert"
      className={cn(
        'rounded-2xl border border-[#232832] bg-[#14171D]',
        compact ? 'p-3.5' : 'p-5',
        className,
      )}
    >
      <div className={cn('flex items-start', compact ? 'gap-2.5' : 'gap-3')}>
        <span
          className={cn(
            'mt-0.5 flex shrink-0 items-center justify-center rounded-xl',
            compact ? 'h-8 w-8' : 'h-10 w-10',
            presentation.tone === 'overdue'
              ? 'bg-[#F87171]/12 text-[#F87171]'
              : 'bg-[#34D399]/12 text-[#34D399]',
          )}
        >
          <Icon className={compact ? 'h-4 w-4' : 'h-5 w-5'} strokeWidth={1.8} />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className={cn('font-semibold text-[#F3F4F6]', compact ? 'text-sm' : 'text-base')}>
            {presentation.title}
          </h3>
          <p
            className={cn(
              'mt-1 leading-relaxed text-[#9CA3AF]',
              compact ? 'text-xs' : 'text-sm',
            )}
          >
            {presentation.description}
          </p>
          <button
            type="button"
            disabled={isRetrying}
            onClick={() => {
              triggerHaptic('light')
              onRetry()
            }}
            className={cn(
              'mt-3 inline-flex items-center gap-2 rounded-xl border border-[#34D399]/35 bg-[#34D399]/12 font-semibold text-[#34D399] transition-colors hover:bg-[#34D399]/20 active:scale-[0.98] disabled:opacity-50',
              compact ? 'px-3 py-1.5 text-xs' : 'px-3.5 py-2 text-sm',
            )}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', isRetrying && 'animate-spin')} strokeWidth={2.2} />
            <span>{isRetrying ? 'Повтор…' : 'Повторить'}</span>
          </button>
        </div>
      </div>
    </div>
  )
}
