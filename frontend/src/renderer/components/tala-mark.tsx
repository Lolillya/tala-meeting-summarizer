/** Tala's mark: two offset rounded lanes, teal (Me) over berry (Others). */
export function TalaMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 20 14" className={className} aria-hidden="true">
      <rect x="0" y="1" width="14" height="5" rx="2.5" className="fill-me" />
      <rect x="6" y="8" width="14" height="5" rx="2.5" className="fill-others" />
    </svg>
  )
}
