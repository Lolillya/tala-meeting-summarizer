import { CircleCheck, CircleX, Loader, RotateCw, TriangleAlert, type LucideIcon } from 'lucide-react'
import type { SettingsApi } from '@api'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { cn } from '@/lib/utils'
import { InlineAlert } from '../record/inline-alert'
import { buildChecks, downloadAnnouncement, type CheckTone } from './setup-model'
import { useSetupCheck } from './use-setup-check'

const STATUS_ICON: Record<CheckTone, { icon: LucideIcon; className: string; label: string }> = {
  ok: { icon: CircleCheck, className: 'text-ok-text', label: 'Ready' },
  warning: { icon: TriangleAlert, className: 'text-warn-text', label: 'Needs attention' },
  // Indigo is for Tala at work: the model download.
  working: { icon: Loader, className: 'animate-spin text-(--color-accent-text)', label: 'Downloading' },
  failed: { icon: CircleX, className: 'text-(--color-danger-text)', label: 'Failed' }
}

/** The "Check your setup" step. It reports and never blocks: Finish setup is the caller's and always works. */
export function SetupCheck({ api }: { api: SettingsApi }) {
  const c = useSetupCheck(api)

  if (c.load === 'offline') {
    return (
      <InlineAlert
        icon={TriangleAlert}
        title="Tala isn't responding"
        action={
          <Button variant="outline" onClick={c.reload}>
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        }
      >
        Close Tala and open it again. Nothing has been recorded.
      </InlineAlert>
    )
  }
  if (!c.devices || !c.status || !c.options) return <div className="h-72" aria-busy="true" />

  const checks = buildChecks(c.devices, c.status, c.options, c.download)
  return (
    <>
      {/* Read out when the model starts downloading, finishes or fails (and again after Try again). */}
      <p role="status" className="sr-only">
        {downloadAnnouncement(c.status, c.download)}
      </p>
      <ul aria-label="Setup checks" className="divide-y divide-(--color-border-subtle)">
      {checks.map((check) => {
        const status = STATUS_ICON[check.tone]
        const StatusIcon = status.icon
        const TrailingIcon = check.icon
        return (
          <li key={check.key} className="flex gap-3 py-3">
            <StatusIcon className={cn('mt-0.5 size-5 shrink-0', status.className)} aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="text-body font-medium">
                {check.title}
                <span className="sr-only"> · {status.label}</span>
              </p>
              <p className="text-body text-fg-secondary tabular-nums">{check.detail}</p>
              {check.bar !== undefined ? <Progress className="mt-2" value={check.bar} aria-label="Whisper model download" /> : null}
              {check.note ? <p className="mt-2 text-caption text-fg-secondary">{check.note}</p> : null}
              {check.retry ? (
                <Button variant="outline" className="mt-2" onClick={c.retryDownload}>
                  <RotateCw aria-hidden="true" />
                  Try again
                </Button>
              ) : null}
            </div>
            <TrailingIcon className="mt-1 size-4 shrink-0 text-fg-muted" aria-hidden="true" />
          </li>
        )
      })}
    </ul>
    </>
  )
}
