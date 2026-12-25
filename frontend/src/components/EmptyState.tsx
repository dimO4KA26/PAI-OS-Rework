import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '../lib/cn'

interface EmptyStateProps {
  icon: LucideIcon
  title: string
  description?: string
  action?: ReactNode
  compact?: boolean
  className?: string
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  compact = false,
  className,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        'rounded-2xl border border-[#232832] bg-[#14171D] text-center',
        compact ? 'px-4 py-5' : 'px-5 py-7',
        className,
      )}
    >
      <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-2xl border border-[#232832] bg-[#0D0F12] text-[#9CA3AF]">
        <Icon className="h-5 w-5" strokeWidth={1.7} />
      </div>
      <p className="mt-3 text-sm font-semibold text-[#F3F4F6]">{title}</p>
      {description && (
        <p className="mx-auto mt-1 max-w-xs text-xs leading-relaxed text-[#9CA3AF]">
          {description}
        </p>
      )}
      {action && <div className="mt-3.5 flex justify-center">{action}</div>}
    </div>
  )
}
