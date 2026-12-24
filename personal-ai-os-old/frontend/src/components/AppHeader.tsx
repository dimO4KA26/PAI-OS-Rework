import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { haptic } from "../lib/telegram";
import { PaiLogo } from "./PaiLogo";

export function AppHeader({
  firstName,
  onSearch,
  onProfile,
}: {
  firstName: string;
  onSearch: () => void;
  onProfile: () => void;
}) {
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8);
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const letter = (firstName || "А").charAt(0).toUpperCase();

  return (
    <div
      className={`sticky top-0 z-30 left-0 right-0 h-[52px] flex items-center justify-between gap-2 px-3 header-safe bg-base border-b ${scrolled ? "border-line" : "border-transparent"}`}
    >
      <div className="flex items-center gap-2.5">
        <PaiLogo />
        <span className="text-md font-bold tracking-[0.06em] text-ink">
          PAI
        </span>
      </div>
      <div className="flex items-center gap-2">
        <button
          type="button"
          aria-label="Поиск"
          onClick={() => {
            onSearch();
            haptic("selection");
          }}
          className="shrink-0 p-1.5 text-muted hover:text-ink transition-colors"
        >
          <Search size={19} strokeWidth={1.6} />
        </button>
        <button
          type="button"
          aria-label="Профиль и настройки"
          onClick={() => {
            onProfile();
            haptic("selection");
          }}
          className="w-9 h-9 shrink-0 rounded-full border border-line bg-raised flex items-center justify-center"
        >
          <span className="text-sm font-medium text-ink">{letter}</span>
        </button>
      </div>
    </div>
  );
}
