import { useEffect, useId, useRef, type ReactNode } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { X } from 'lucide-react'

interface BottomSheetProps {
  open: boolean
  onClose: () => void
  title: string
  description?: string
  children: ReactNode
  className?: string
}

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'

/** Shared accessible bottom sheet: backdrop, Escape, focus trap and safe areas. */
export function BottomSheet({
  open,
  onClose,
  title,
  description,
  children,
  className = '',
}: BottomSheetProps) {
  const titleId = useId()
  const panelRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const onCloseRef = useRef(onClose)

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const focusFrame = window.requestAnimationFrame(() => closeRef.current?.focus())

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !panelRef.current) return
      const focusable = Array.from(panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (element) => element.tabIndex !== -1,
      )
      if (focusable.length === 0) {
        event.preventDefault()
        panelRef.current.focus()
        return
      }
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (!first || !last) return
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => {
      window.cancelAnimationFrame(focusFrame)
      document.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = previousOverflow
      previousFocus?.focus()
    }
  }, [open])

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50">
          <motion.div
            aria-hidden="true"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            onClick={() => onCloseRef.current()}
            className="absolute inset-0 bg-[#0D0F12]/78 backdrop-blur-md"
          />
          <motion.section
            ref={panelRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby={titleId}
            tabIndex={-1}
            initial={{ y: '100%' }}
            animate={{ y: 0 }}
            exit={{ y: '100%' }}
            transition={{ type: 'spring', stiffness: 380, damping: 36 }}
            className={`absolute inset-x-0 bottom-0 mx-auto max-h-[92dvh] w-full max-w-lg overflow-y-auto overscroll-contain rounded-t-3xl border border-b-0 border-[#232832] bg-[#14171D] shadow-[0_-20px_60px_rgba(0,0,0,0.6)] ${className}`}
          >
            <div className="pb-safe">
              <div className="mx-auto mt-2.5 h-1 w-10 rounded-full bg-[#3A4354]" aria-hidden="true" />
              <header className="flex items-start justify-between gap-3 px-5 pb-3 pt-4">
                <div className="min-w-0">
                  <h2 id={titleId} className="break-words text-lg font-bold tracking-tight text-[#F3F4F6]">
                    {title}
                  </h2>
                  {description && (
                    <p className="mt-1 text-xs leading-relaxed text-[#9CA3AF]">{description}</p>
                  )}
                </div>
                <button
                  ref={closeRef}
                  type="button"
                  aria-label="Закрыть шторку"
                  onClick={() => onCloseRef.current()}
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[#232832] bg-[#0D0F12] text-[#9CA3AF] transition-colors hover:text-[#F3F4F6]"
                >
                  <X className="h-4 w-4" />
                </button>
              </header>
              <div className="px-5 pb-5">{children}</div>
            </div>
          </motion.section>
        </div>
      )}
    </AnimatePresence>
  )
}
