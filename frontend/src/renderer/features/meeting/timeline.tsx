import type { KeyboardEvent, PointerEvent } from 'react'
import { cn } from '@/lib/utils'
import { formatPosition } from '@/lib/format'
import { laneTicks, type Lanes } from '@/lib/lanes'

interface TimelineProps {
  lanes: Lanes
  /** The meeting's length in seconds: the right-hand end of the lanes. */
  spanS: number
  /** Draws a marker at the audio position, and turns the lanes into a slider that moves it. */
  position?: number
  onSeek?: (seconds: number) => void
  /** The small version in the side panel: thin lanes, no time axis. */
  compact?: boolean
  /** Names the picture for people who can't see it. */
  label: string
}

const LANES = [
  { track: 'me', label: 'Me', text: 'text-me', bar: 'bg-me' },
  { track: 'others', label: 'Others', text: 'text-others', bar: 'bg-others' }
] as const

const KEY_STEP_S = 5
const KEY_BIG_STEP_S = 30

/** Tala's signature on a finished meeting: who spoke when, one lane per track. Teal is Me, berry is Others. */
export function Timeline({ lanes, spanS, position, onSeek, compact = false, label }: TimelineProps) {
  const span = Math.max(1, spanS)
  const pct = (seconds: number): string => `${Math.min(100, Math.max(0, (seconds / span) * 100))}%`
  // A tick that sits at the very end would run past the lane.
  const ticks = laneTicks(span).filter((t) => t / span <= 0.9)
  const interactive = onSeek !== undefined && position !== undefined

  const seekFromPointer = (e: PointerEvent<HTMLDivElement>): void => {
    const box = e.currentTarget.querySelector('[data-lanes]')?.getBoundingClientRect()
    if (!box || box.width === 0) return
    onSeek?.(Math.min(span, Math.max(0, ((e.clientX - box.left) / box.width) * span)))
  }
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>): void => {
    if (position === undefined) return
    const to: Record<string, number> = {
      ArrowLeft: position - KEY_STEP_S,
      ArrowDown: position - KEY_STEP_S,
      ArrowRight: position + KEY_STEP_S,
      ArrowUp: position + KEY_STEP_S,
      PageDown: position - KEY_BIG_STEP_S,
      PageUp: position + KEY_BIG_STEP_S,
      Home: 0,
      End: span
    }
    if (e.key in to) {
      e.preventDefault()
      onSeek?.(Math.min(span, Math.max(0, to[e.key])))
    }
  }

  return (
    <div
      {...(interactive
        ? {
            role: 'slider',
            tabIndex: 0,
            'aria-label': label,
            'aria-valuemin': 0,
            'aria-valuemax': Math.round(span),
            'aria-valuenow': Math.round(position),
            'aria-valuetext': `${formatPosition(position)} of ${formatPosition(span)}`,
            onPointerDown: seekFromPointer,
            onKeyDown
          }
        : { role: 'img', 'aria-label': label })}
      className={cn('relative grid grid-cols-[auto_1fr] items-center gap-x-4', compact ? 'gap-y-1.5' : 'gap-y-2', interactive && 'cursor-pointer rounded-md')}
    >
      {LANES.map(({ track, label: name, text, bar }) => (
        <div key={track} className="contents">
          <span className={cn('text-label', text, compact && 'text-caption')} aria-hidden="true">
            {name}
          </span>
          <div data-lanes={track === 'me' ? '' : undefined} className={cn('relative overflow-hidden rounded-full bg-secondary', compact ? 'h-2' : 'h-4')} aria-hidden="true">
            {lanes[track].map((s) => (
              <span key={s.start_s} className={cn('absolute inset-y-0 min-w-0.5 rounded-sm', bar)} style={{ left: pct(s.start_s), width: `${Math.max(0, ((s.end_s - s.start_s) / span) * 100)}%` }} />
            ))}
          </div>
        </div>
      ))}
      {compact ? null : (
        <>
          <span aria-hidden="true" />
          <div className="relative h-4 font-code text-caption tabular-nums text-fg-muted" aria-hidden="true">
            {ticks.map((tick) => (
              <span key={tick} className="absolute" style={{ left: pct(tick) }}>
                {formatPosition(tick)}
              </span>
            ))}
          </div>
        </>
      )}
      {position !== undefined && position > 0 ? (
        // The marker sits over the lanes: the lane column starts after the label and its gap.
        <div className="pointer-events-none absolute inset-0 grid grid-cols-[auto_1fr] gap-x-4" aria-hidden="true">
          <span className={cn('invisible text-label', compact && 'text-caption')}>Others</span>
          <div className="relative">
            <span className="absolute -top-1 bottom-5 w-0.5 -translate-x-1/2 bg-foreground" style={{ left: pct(position) }} />
          </div>
        </div>
      ) : null}
    </div>
  )
}
