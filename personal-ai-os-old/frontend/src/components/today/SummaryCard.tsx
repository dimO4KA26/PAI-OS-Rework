export function SummaryCard({ summary }: { summary: string }) {
  return (
    <section className="mt-8 rounded-2xl border border-line border-l-2 border-l-accent bg-raised p-5">
      <h3 className="flex items-center gap-1.5 text-xs font-medium text-accent mb-2">
        <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />
        Твой день
      </h3>
      <p className="text-md leading-relaxed text-ink">{summary}</p>
    </section>
  );
}
