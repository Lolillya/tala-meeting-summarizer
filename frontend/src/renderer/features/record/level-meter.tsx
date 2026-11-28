import type { LucideIcon } from 'lucide-react'
import { cn } from '@/lib/utils'

export type MeterStatus = 'ok' | 'silent' | 'not_found' | 'blocked'

const STATUS_TEXT: Record<Exclude<MeterStatus, 'ok'>, string> = {
  silent: 'No sound',
  not_found: 'Not found',
  blocked: 'Blocked by Windows'
}

interface LevelMeterProps {
  icon: LucideIcon
  label: string
  deviceName: string | null
  status: MeterStatus
  /** Peak level, 0 to 1. `null` when the track isn't open. */
  level: number | null
}

/** Indigo is for live levels. A meter with no device, or no sound, has no fill. */
export function LevelMeter({ icon: Icon, label, deviceName, status, level }: LevelMeterProps) {
  const percent = status === 'ok' && level !== null ? Math.round(Math.min(1, Math.max(0, level)) * 100) : 0
  return (
    <div>
      <div className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-2 text-body font-medium">
          <Icon className="size-4 shrink-0 text-fg-secondary" aria-hidden="true" />
          {label}
        </span>
        <span className={cn('truncate text-caption tabular-nums', status === 'ok' ? 'text-fg-muted' : 'text-warn-text')}>
          {status === 'ok' ? deviceName : STATUS_TEXT[status]}
        </span>
      </div>
      <div
        role="meter"
        aria-label={`${label} level`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="mt-2 h-2 overflow-hidden rounded-full bg-secondary"
      >
        <div className="h-full rounded-full bg-live" style={{ width: `${percent}%` }} />
      </div>
    </div>
  )
}
