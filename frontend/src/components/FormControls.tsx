import type { InputHTMLAttributes, ReactNode } from 'react'
import { LoaderCircle, Plus } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { cn } from '../lib/cn'

/** Small shared pieces of the «Прогресс» create forms (OLED palette). */

const INPUT_CLASS =
  'w-full min-w-0 rounded-xl border border-[#232832] bg-[#0D0F12] px-3 py-2.5 text-sm text-[#F3F4F6] placeholder-[#6B7280] transition-colors focus:border-[#34D399] disabled:opacity-50'

interface TextFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'className'> {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  /** JetBrains Mono for numbers and dates. */
  numeric?: boolean
  hint?: string
  /** Validation message shown under the field; also paints the border red. */
  error?: string | null
  className?: string
}

export function TextField({ id, label, value, onChange, numeric = false, hint, error, className, ...rest }: TextFieldProps) {
  return (
    <div className={cn('min-w-0', className)}>
      <label htmlFor={id} className="block text-[11px] font-medium text-[#9CA3AF]">
        {label}
      </label>
      <input
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        autoComplete="off"
        aria-invalid={Boolean(error)}
        className={cn(INPUT_CLASS, 'mt-1.5', numeric && 'num', error && 'border-[#F87171] focus:border-[#F87171] focus-visible:outline-[#F87171]!')}
        {...rest}
      />
      {error ? (
        <p className="mt-1 text-[10px] leading-relaxed text-[#F87171]">{error}</p>
      ) : (
        hint && <p className="mt-1 text-[10px] leading-relaxed text-[#6B7280]">{hint}</p>
      )}
    </div>
  )
}

export function TextAreaField({
  id,
  label,
  value,
  onChange,
  placeholder,
  disabled,
  rows = 2,
  maxLength,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  disabled?: boolean
  rows?: number
  maxLength?: number
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-[11px] font-medium text-[#9CA3AF]">
        {label}
      </label>
      <textarea
        id={id}
        value={value}
        rows={rows}
        maxLength={maxLength}
        disabled={disabled}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className={cn(INPUT_CLASS, 'mt-1.5 resize-none leading-relaxed')}
      />
    </div>
  )
}

/** Single-choice chips. With `allowClear` a second tap removes the choice. */
export function OptionChips<T extends string | number>({
  label,
  options,
  value,
  onChange,
  disabled = false,
  allowClear = false,
  numeric = false,
}: {
  label: string
  options: ReadonlyArray<{ value: T; label: string }>
  value: T | null
  onChange: (value: T | null) => void
  disabled?: boolean
  allowClear?: boolean
  numeric?: boolean
}) {
  return (
    <div role="group" aria-label={label}>
      <p className="text-[11px] font-medium text-[#9CA3AF]">{label}</p>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        {options.map((option) => {
          const active = option.value === value
          return (
            <button
              key={String(option.value)}
              type="button"
              aria-pressed={active}
              disabled={disabled}
              onClick={() => onChange(active && allowClear ? null : option.value)}
              className={cn(
                'min-h-9 rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-50',
                numeric && 'num min-w-9',
                active
                  ? 'border-[#34D399]/55 bg-[#34D399]/12 text-[#34D399]'
                  : 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF] hover:text-[#F3F4F6]',
              )}
            >
              {option.label}
            </button>
          )
        })}
      </div>
    </div>
  )
}

export function FormError({ message }: { message: string | null }) {
  if (!message) return null
  return (
    <p role="alert" className="rounded-xl border border-[#F87171]/25 bg-[#F87171]/8 px-3 py-2.5 text-xs leading-relaxed text-[#F87171]">
      {message}
    </p>
  )
}

export function PrimaryButton({
  children,
  busy = false,
  busyLabel = 'Сохраняем…',
  type = 'button',
  disabled = false,
  onClick,
  className,
}: {
  children: ReactNode
  busy?: boolean
  busyLabel?: string
  type?: 'button' | 'submit'
  disabled?: boolean
  onClick?: () => void
  className?: string
}) {
  return (
    <button
      type={type}
      disabled={busy || disabled}
      onClick={onClick}
      className={cn(
        'flex min-h-11 items-center justify-center gap-2 rounded-xl bg-[#34D399] px-4 py-2.5 text-sm font-bold text-[#0D0F12] transition-transform hover:bg-[#4ADE80] active:scale-[0.99] disabled:opacity-50',
        className,
      )}
    >
      {busy && <LoaderCircle className="h-4 w-4 animate-spin" />}
      {busy ? busyLabel : children}
    </button>
  )
}

export function SecondaryButton({
  children,
  disabled = false,
  onClick,
  tone = 'muted',
  className,
}: {
  children: ReactNode
  disabled?: boolean
  onClick: () => void
  tone?: 'muted' | 'danger'
  className?: string
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'flex min-h-11 items-center justify-center gap-2 rounded-xl border px-4 py-2.5 text-sm font-semibold transition-colors disabled:opacity-50',
        tone === 'danger'
          ? 'border-[#F87171]/30 bg-[#F87171]/8 text-[#F87171]'
          : 'border-[#232832] bg-[#0D0F12] text-[#9CA3AF] hover:text-[#F3F4F6]',
        className,
      )}
    >
      {children}
    </button>
  )
}

/** Accent «+ …» button used at the top of a sheet and in empty states. */
export function AddButton({
  children,
  onClick,
  id,
  icon: Icon = Plus,
  disabled = false,
  wide = false,
}: {
  children: ReactNode
  onClick: () => void
  id?: string
  icon?: LucideIcon
  disabled?: boolean
  wide?: boolean
}) {
  return (
    <button
      id={id}
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'inline-flex min-h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl border border-[#34D399]/35 bg-[#34D399]/12 px-3 py-2 text-xs font-semibold text-[#34D399] transition-colors hover:bg-[#34D399]/20 disabled:opacity-50',
        wide && 'w-full',
      )}
    >
      <Icon className="h-3.5 w-3.5" strokeWidth={2.4} />
      {children}
    </button>
  )
}
