import { useCallback } from "react";
import { House, SquareCheck, Library, ChartNoAxesColumn, Plus } from "lucide-react";
import { haptic } from "../lib/telegram";
import type { LucideIcon } from "lucide-react";

export type TabId = "today" | "plan" | "base" | "progress";

type TabIcon = LucideIcon;

interface Tab {
  readonly id: TabId;
  readonly label: string;
  readonly Icon: TabIcon;
}

const TABS: ReadonlyArray<Tab> = [
  { id: "today", label: "Сегодня", Icon: House },
  { id: "plan", label: "План", Icon: SquareCheck },
  { id: "base", label: "База", Icon: Library },
  { id: "progress", label: "Прогресс", Icon: ChartNoAxesColumn },
];

export function BottomNav({
  sheetOpen,
  onToggleCapture,
  activeTab,
  onSelectTab,
}: {
  sheetOpen: boolean;
  onToggleCapture: () => void;
  activeTab: TabId;
  onSelectTab: (tab: TabId) => void;
}) {
  const handleTab = useCallback(
    (tabId: TabId) => {
      haptic("selection");
      onSelectTab(tabId);
    },
    [onSelectTab],
  );

  return (
    <div className="fixed inset-x-0 bottom-0 z-40 flex justify-center px-4 pointer-events-none nav-safe">
      <nav
        className="pointer-events-auto w-full max-w-[448px] h-[64px] shrink-0 rounded-full border border-line bg-raised flex items-center justify-between px-3 py-2 relative"
      >
        <div className="flex items-center gap-1 w-full">
          <div className="flex-1 flex justify-start gap-1">
            {TABS.slice(0, 2).map((tab) => {
              const isActive = tab.id === activeTab;
              return (
                <button
                  key={tab.id}
                  type="button"
                  aria-current={isActive ? "page" : undefined}
                  aria-pressed={isActive}
                  className={`flex flex-col items-center justify-center gap-0.5 rounded-xl px-1.5 py-1 active:scale-[0.95] transition-transform ${
                    isActive ? "bg-accent/12" : ""
                  }`}
                  onClick={() => handleTab(tab.id)}
                >
                  <tab.Icon
                    className={`w-[21px] h-[21px] shrink-0 ${
                      isActive ? "text-accent" : "text-muted"
                    }`}
                  />
                  <span
                    className={`text-[11px] font-medium leading-none ${
                      isActive ? "text-ink" : "text-muted"
                    }`}
                  >
                    {tab.label}
                  </span>
                </button>
              );
            })}
          </div>
          <div className="w-[50px]" aria-hidden="true" />
          <div className="flex-1 flex justify-end gap-1">
            {TABS.slice(2, 4).map((tab) => {
              const isActive = tab.id === activeTab;
              return (
                <button
                  key={tab.id}
                  type="button"
                  aria-current={isActive ? "page" : undefined}
                  aria-pressed={isActive}
                  className={`flex flex-col items-center justify-center gap-0.5 rounded-xl px-1.5 py-1 active:scale-[0.95] transition-transform ${
                    isActive ? "bg-accent/12" : ""
                  }`}
                  onClick={() => handleTab(tab.id)}
                >
                  <tab.Icon
                    className={`w-[21px] h-[21px] shrink-0 ${
                      isActive ? "text-accent" : "text-muted"
                    }`}
                  />
                  <span
                    className={`text-[11px] font-medium leading-none ${
                      isActive ? "text-ink" : "text-muted"
                    }`}
                  >
                    {tab.label}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        <button
          type="button"
          aria-label="Новый захват"
          aria-expanded={sheetOpen}
          className={`absolute left-1/2 top-[50%] -translate-x-1/2 -translate-y-[50%] flex items-center justify-center w-[50px] h-[50px] shrink-0 rounded-full bg-accent shadow-md active:scale-[0.96] transition-transform duration-200 ease-out ${
            sheetOpen ? "rotate-45" : ""
          }`}
          onClick={() => {
            onToggleCapture();
            haptic("medium");
          }}
        >
          <Plus size={24} strokeWidth={2.4} className="text-base" />
        </button>
      </nav>
    </div>
  );
}
