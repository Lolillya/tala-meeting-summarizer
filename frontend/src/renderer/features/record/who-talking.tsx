import { cn } from '@/lib/utils'
import { formatPosition } from '@/lib/format'
import { laneSpan, laneTicks, type Lanes } from '@/lib/lanes'

interface WhoTalkingProps {
  lanes: Lanes
  elapsedS: number
  hint: string
}

const LANES = [
  { track: 'me', label: 'Me', text: 'text-me', bar: 'bg-me' },
  { track: 'others', label: 'Others', text: 'text-others', bar: 'bg-others' }
] as const

/** Tala's signature: who spoke when, one lane per track. Teal is Me, berry is Others. */
export function WhoTalking({ lanes, elapsedS, hint }: WhoTalkingProps) {
  const span = laneSpan(elapsedS)
  return (
    <section aria-labelledby="who-talking">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h2 id="who-talking" className="text-label">
          Who&apos;s talking
        </h2>
        <p className="text-caption text-fg-muted">{hint}</p>
      </div>
      <div className="mt-4 grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-3" role="img" aria-label="Who is talking over time, one lane for Me and one for Others">
        {LANES.map(({ track, label, text, bar }) => (
          <div key={track} className="contents">
            <span className={cn('text-label', text)}>{label}</span>
            <div className="relative h-3.5 overflow-hidden rounded-full bg-secondary">
              {lanes[track].map((s) => (
                <span
                  key={s.start_s}
                  className={cn('absolute inset-y-0 rounded-full', bar)}
                  style={{ left: `${(s.start_s / span) * 100}%`, width: `${((s.end_s - s.start_s) / span) * 100}%` }}
                />
              ))}
            </div>
          </div>
        ))}
        <span aria-hidden="true" />
        <div className="relative h-4 text-caption tabular-nums text-fg-muted" aria-hidden="true">
          {laneTicks(span).map((tick) => (
            <span key={tick} className="absolute font-code" style={{ left: `${(tick / span) * 100}%` }}>
              {formatPosition(tick)}
            </span>
          ))}
        </div>
      </div>
    </section>
  )
}
