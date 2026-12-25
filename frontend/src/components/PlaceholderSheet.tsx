import { useEffect } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowRight, Sparkles, X } from 'lucide-react'

interface PlaceholderSheetProps {
  open: boolean
  onClose: () => void
  onGoToPlan: () => void
}

/**
 * Neat minimal entry point for «+» in Этап 8a.
 * Full CaptureSheet (text / link / photo / voice) is planned for Этап 8b.
 */
export function PlaceholderSheet({ open, onClose, onGoToPlan }: PlaceholderSheetProps) {
  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  return (
    <AnimatePresence>
      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Быстрое добавление"
          className="fixed inset-0 z-50 flex items-end justify-center"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#0D0F12]/75 backdrop-blur-md"
          />

          <motion.div
            initial={{ opacity: 0, y: 28, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 20, scale: 0.98 }}
            transition={{ type: 'spring', stiffness: 420, damping: 34 }}
            className="relative z-10 mx-3 mb-[calc(var(--nav-height)+env(safe-area-inset-bottom,0px)+12px)] w-full max-w-md rounded-3xl border border-[#232832] bg-[#14171D] p-5 shadow-[0_24px_60px_rgba(0,0,0,0.65)]"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <span className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[#34D399]/15 text-[#34D399]">
                  <Sparkles className="h-5 w-5" />
                </span>
                <div>
                  <h2 className="text-base font-semibold text-[#F3F4F6]">Быстрый ввод</h2>
                  <p className="text-xs text-[#9CA3AF]">Этап 8a · каркас Mini App</p>
                </div>
              </div>
              <button
                type="button"
                aria-label="Закрыть"
                onClick={onClose}
                className="flex h-8 w-8 items-center justify-center rounded-xl border border-[#232832] bg-[#0D0F12] text-[#9CA3AF] hover:text-[#F3F4F6]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <p className="mt-4 text-sm leading-relaxed text-[#9CA3AF]">
              Полноценная шторка захвата (текст, ссылка, фото и голос) появится на следующем этапе{' '}
              <span className="text-[#F3F4F6]">8b</span>. Уже сейчас можно добавить задачу прямо на
              экране «План».
            </p>

            <div className="mt-5 flex flex-col gap-2">
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onGoToPlan()
                }}
                className="flex items-center justify-between rounded-2xl bg-[#34D399] px-4 py-3 text-sm font-semibold text-[#0D0F12] transition-colors hover:bg-[#4ADE80]"
              >
                <span>Добавить задачу в «План»</span>
                <ArrowRight className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-2xl border border-[#232832] bg-[#0D0F12] px-4 py-2.5 text-sm font-medium text-[#9CA3AF] hover:text-[#F3F4F6]"
              >
                Закрыть
              </button>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
