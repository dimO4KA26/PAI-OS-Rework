import { CalendarCheck2, Database, ListTodo, Plus, TrendingUp } from 'lucide-react'
import { triggerHaptic } from '../api/telegram'
import { cn } from '../lib/cn'

export type NavTab = 'today' | 'plan' | 'base' | 'progress'

interface BottomNavProps {
  activeTab: NavTab
  onSelectTab: (tab: NavTab) => void
  onPlusClick: () => void
}

export function BottomNav({ activeTab, onSelectTab, onPlusClick }: BottomNavProps) {
  const handleSelect = (tab: NavTab) => {
    triggerHaptic('selection')
    onSelectTab(tab)
  }

  return (
    <nav
      aria-label="Основная навигация"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-[#232832] bg-[#0D0F12]/95 backdrop-blur-md pb-safe"
    >
      <div className="mx-auto grid h-[72px] max-w-lg grid-cols-5 items-center px-2">
        <NavButton
          label="Сегодня"
          icon={CalendarCheck2}
          active={activeTab === 'today'}
          onClick={() => handleSelect('today')}
        />
        <NavButton
          label="План"
          icon={ListTodo}
          active={activeTab === 'plan'}
          onClick={() => handleSelect('plan')}
        />

        <div className="flex items-center justify-center">
          <button
            type="button"
            aria-label="Добавить запись"
            onClick={() => {
              triggerHaptic('light')
              onPlusClick()
            }}
            className="relative -mt-5 flex h-[52px] w-[52px] items-center justify-center rounded-full bg-[#34D399] text-[#0D0F12] shadow-[0_6px_22px_rgba(52,211,153,0.34)] transition-transform duration-150 hover:bg-[#4ADE80] active:scale-95"
          >
            <Plus className="h-6 w-6" strokeWidth={2.5} />
          </button>
        </div>

        <NavButton
          label="База"
          icon={Database}
          active={activeTab === 'base'}
          onClick={() => handleSelect('base')}
        />
        <NavButton
          label="Прогресс"
          icon={TrendingUp}
          active={activeTab === 'progress'}
          onClick={() => handleSelect('progress')}
        />
      </div>
    </nav>
  )
}

interface NavButtonProps {
  label: string
  icon: typeof CalendarCheck2
  active: boolean
  onClick: () => void
}

function NavButton({ label, icon: Icon, active, onClick }: NavButtonProps) {
  return (
    <button
      type="button"
      aria-current={active ? 'page' : undefined}
      onClick={onClick}
      className={cn(
        'flex h-full flex-col items-center justify-center gap-1 rounded-xl transition-colors',
        active ? 'text-[#34D399]' : 'text-[#9CA3AF] hover:text-[#F3F4F6]',
      )}
    >
      <Icon className="h-5 w-5" strokeWidth={active ? 2.1 : 1.7} />
      <span className="text-[11px] font-medium leading-none">{label}</span>
    </button>
  )
}
