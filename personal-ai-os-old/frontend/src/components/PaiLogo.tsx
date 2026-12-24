export function PaiLogo({ className }: { className?: string }) {
  return (
    <div
      className={`inline-flex shrink-0 items-center justify-center w-[34px] h-[34px] rounded-xl border border-line bg-raised ${className ?? ""}`}
      aria-hidden="true"
    >
      <svg
        width="20"
        height="24"
        viewBox="0 0 20 24"
        fill="none"
        stroke="currentColor"
        strokeLinecap="round"
        strokeLinejoin="round"
        strokeWidth="1.9"
      >
        <path d="M4 5V20" />
        <path d="M4 10L7 10M4 10Q7 10 7 6M7 6L4 6" />
        <path d="M10 20L12 9L14 20" />
        <path d="M10.8 14.5L13.2 14.5" style={{ stroke: "var(--color-accent)" }} />
        <path d="M16 5V18" />
        <circle cx="16" cy="3" r="1.2" style={{ fill: "var(--color-accent)" }} />
      </svg>
    </div>
  );
}
