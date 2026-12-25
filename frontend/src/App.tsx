import { useEffect, useState } from 'react'
import { AnimatePresence, MotionConfig, motion } from 'framer-motion'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { initTelegramWebApp, isInsideTelegramWebApp } from './api/telegram'
import { BottomNav, type NavTab } from './components/BottomNav'
import { PlaceholderSheet } from './components/PlaceholderSheet'
import { ToastBar } from './components/ToastBar'
import { ToastProvider } from './context/ToastContext'
import { BaseScreen } from './screens/BaseScreen'
import { PlanScreen } from './screens/PlanScreen'
import { ProgressScreen } from './screens/ProgressScreen'
import { TodayScreen } from './screens/TodayScreen'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: true,
      refetchOnReconnect: true,
    },
  },
})

export function AppShell() {
  const [activeTab, setActiveTab] = useState<NavTab>('today')
  const [plusOpen, setPlusOpen] = useState(false)

  useEffect(() => {
    initTelegramWebApp()
    // Telegram WebApp script loads with defer; re-run once loaded if present
    const timer = window.setTimeout(() => {
      if (isInsideTelegramWebApp()) {
        initTelegramWebApp()
      }
    }, 250)
    return () => window.clearTimeout(timer)
  }, [])

  return (
    <div className="min-h-screen bg-[#0D0F12] text-[#F3F4F6]">
      <main className="mx-auto w-full max-w-lg px-4 pt-4 pb-[calc(var(--nav-height)+env(safe-area-inset-bottom,0px)+28px)] pt-safe">
        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={activeTab}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16, ease: 'easeOut' }}
          >
            {activeTab === 'today' && <TodayScreen onGoToPlan={() => setActiveTab('plan')} />}
            {activeTab === 'plan' && <PlanScreen />}
            {activeTab === 'base' && <BaseScreen />}
            {activeTab === 'progress' && <ProgressScreen />}
          </motion.div>
        </AnimatePresence>
      </main>

      <BottomNav
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        onPlusClick={() => setPlusOpen(true)}
      />

      <ToastBar />

      <PlaceholderSheet
        open={plusOpen}
        onClose={() => setPlusOpen(false)}
        onGoToPlan={() => setActiveTab('plan')}
      />
    </div>
  )
}

export default function App() {
  return (
    <MotionConfig reducedMotion="user">
      <QueryClientProvider client={queryClient}>
        <ToastProvider>
          <AppShell />
        </ToastProvider>
      </QueryClientProvider>
    </MotionConfig>
  )
}
