import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowLeft,
  AudioLines,
  Circle,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleX,
  HardDrive,
  Loader,
  Plus,
  RotateCw,
  Settings,
  Trash2,
  TriangleAlert,
  VolumeX,
  type LucideIcon
} from 'lucide-react'
import type { ProcessingApi } from '@api'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { formatClock, formatDuration, formatMeetingRange } from '@/lib/format'
import { cn } from '@/lib/utils'
import { DeleteMeetingDialog } from '@/features/meetings/delete-meeting-dialog'
import { StatusPill } from '@/features/meetings/status-pill'
import { InlineAlert } from '@/features/record/inline-alert'
import { buildProcessing, type FooterAction, type Step, type StepTone } from './processing-model'
import { useProcessing } from './use-processing'

interface ProcessingScreenProps {
  api: ProcessingApi
  meetingId: string
  /** The recording stopped because the disk was full (the Record screen knows, and says so here). */
  diskFull?: boolean
  onBack: () => void
  onNewRecording: () => void
  /** Opens Tala's own Settings. There is no Settings screen yet, so the app passes nothing and Open settings is left out. */
  onOpenSettings?: () => void
  /** The transcript or summary is ready: open the Meeting screen. */
  onOpenMeeting: (meetingId: string) => void
  /** The meeting was deleted. */
  onDeleted: () => void
}

const TONES: Record<StepTone, { icon: LucideIcon; className: string; spin?: boolean }> = {
  done: { icon: CircleCheck, className: 'text-ok-text' },
  // Indigo is for Tala at work.
  working: { icon: Loader, className: 'text-live', spin: true },
  failed: { icon: CircleX, className: 'text-(--color-danger-text)' },
  warn: { icon: CircleAlert, className: 'text-warn-text' },
  silent: { icon: VolumeX, className: 'text-(--color-danger-text)' },
  waiting: { icon: Circle, className: 'text-fg-muted' },
  idle: { icon: CircleDashed, className: 'text-fg-muted' }
}

function StepRow({ step }: { step: Step }) {
  const { icon: Icon, className, spin } = TONES[step.tone]
  const emphasised = step.bar !== undefined || step.note !== undefined
  return (
    <li>
      <div className="flex items-center gap-3">
        <Icon className={cn('size-5 shrink-0', className, spin && 'animate-spin')} aria-hidden="true" />
        <span className={cn('min-w-0 flex-1 text-body', emphasised && 'font-medium', step.tone === 'waiting' && 'text-fg-secondary')}>{step.label}</span>
        {step.detail ? <span className={cn('shrink-0 whitespace-nowrap text-body-sm tabular-nums', step.tone === 'waiting' ? 'text-fg-muted' : 'text-fg-secondary')}>{step.detail}</span> : null}
      </div>
      {step.bar ? <Progress className="mt-2" value={step.bar.percent} tone={step.bar.tone} aria-label={step.label} /> : null}
      {step.note ? <p className="mt-2 text-caption text-fg-secondary">{step.note}</p> : null}
    </li>
  )
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <dt className="text-body text-fg-secondary">{label}</dt>
      <dd className="min-w-0 break-words text-right text-body">{value}</dd>
    </div>
  )
}

export function ProcessingScreen({ api, meetingId, diskFull = false, onBack, onNewRecording, onOpenSettings, onOpenMeeting, onDeleted }: ProcessingScreenProps) {
  const p = useProcessing(api, meetingId)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const handedOver = useRef(false)
  const deleteOpener = useRef<HTMLElement | null>(null)
  const { meeting } = p

  // Done here: the transcript is ready (or the summary is). The Meeting screen takes over, once.
  const finished = meeting?.status === 'transcript_ready' || meeting?.status === 'done' || meeting?.status === 'summary_failed'
  useEffect(() => {
    if (finished && !handedOver.current) {
      handedOver.current = true
      onOpenMeeting(meetingId)
    }
  }, [finished, meetingId, onOpenMeeting])

  if (p.load === 'missing') {
    return (
      <div className="h-full overflow-y-auto px-10 py-10">
        <InlineAlert
          icon={TriangleAlert}
          title="Tala can't find this meeting"
          action={
            <Button variant="outline" onClick={onBack}>
              <ArrowLeft aria-hidden="true" />
              Back to meetings
            </Button>
          }
        >
          It may have been deleted. Your other meetings are still on this PC.
        </InlineAlert>
      </div>
    )
  }
  if (p.load === 'offline') {
    return (
      <div className="h-full overflow-y-auto px-10 py-10">
        <InlineAlert
          icon={TriangleAlert}
          title="Tala isn't responding"
          action={
            <Button variant="outline" onClick={p.reload}>
              <RotateCw aria-hidden="true" />
              Try again
            </Button>
          }
        >
          Close Tala and open it again. Your meetings are saved on this PC.
        </InlineAlert>
      </div>
    )
  }
  if (!meeting || finished) return <div className="h-full" aria-busy="true" />

  const model = buildProcessing(meeting, p.job)
  const people = meeting.attendees.trim()
  const buttons: Record<FooterAction, ReactNode> = {
    back: (
      <Button variant="outline" onClick={onBack}>
        <ArrowLeft aria-hidden="true" />
        Back to meetings
      </Button>
    ),
    'try-again': (
      <Button disabled={p.busy} onClick={() => void p.transcribe()}>
        <RotateCw aria-hidden="true" />
        Try again
      </Button>
    ),
    'use-base': (
      <Button variant="outline" disabled={p.busy} onClick={() => void p.transcribe({ whisper_model: 'base' })}>
        Use base model
      </Button>
    ),
    'transcribe-now': (
      <Button disabled={p.busy} onClick={() => void p.transcribe()}>
        <AudioLines aria-hidden="true" />
        Transcribe now
      </Button>
    ),
    'open-settings': (
      <Button variant="outline" onClick={() => onOpenSettings?.()}>
        <Settings aria-hidden="true" />
        Open settings
      </Button>
    ),
    delete: (
      <Button
        variant="outline"
        onClick={(e) => {
          deleteOpener.current = e.currentTarget
          setConfirmDelete(true)
        }}
      >
        <Trash2 aria-hidden="true" />
        Delete meeting
      </Button>
    ),
    'new-recording': (
      <Button onClick={onNewRecording}>
        <Plus aria-hidden="true" />
        New recording
      </Button>
    )
  }

  return (
    <div className="h-full overflow-y-auto px-10 py-10">
      <header>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="min-w-0 break-words text-h1">{meeting.title}</h1>
          {/* Read out when the status or the percentage changes. */}
          <div role="status">
            <StatusPill status={model.badge.status} progress={model.badge.percent} />
          </div>
        </div>
        <p className="mt-1 break-words text-body text-fg-secondary tabular-nums">
          {formatMeetingRange(meeting.started_at, meeting.ended_at)}
          {meeting.duration_s > 0 ? ` · ${formatDuration(meeting.duration_s)}` : ''}
          {people ? ` · ${people}` : ''}
        </p>
      </header>

      {diskFull && meeting.status === 'transcribing' ? (
        <div className="mt-6">
          <InlineAlert icon={HardDrive} title="Recording stopped because the disk is full">
            Tala saved everything up to {meeting.ended_at ? formatClock(meeting.ended_at) : 'that point'} and is transcribing it now. Free up space on this PC before your next recording.
          </InlineAlert>
        </div>
      ) : null}

      {p.actionError ? (
        <div className="mt-6">
          <InlineAlert
            icon={TriangleAlert}
            title="Tala couldn't start the transcription"
            action={
              <Button variant="outline" onClick={p.dismissActionError}>
                Close
              </Button>
            }
          >
            {p.actionError}
          </InlineAlert>
        </div>
      ) : null}

      <div className="mt-6 flex flex-wrap items-start gap-x-6 gap-y-8">
        <section aria-label="Progress" className="min-w-80 flex-1 rounded-lg border bg-card p-6">
          <ol className="flex flex-col gap-5">
            {model.steps.map((step) => (
              <StepRow key={step.key} step={step} />
            ))}
          </ol>
          <div className="mt-5 flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-t pt-5">
            <p className="min-w-48 flex-1 text-body-sm text-fg-secondary">{model.footer.text}</p>
            <div className="flex flex-wrap justify-end gap-2">
              {model.footer.actions
                .filter((a) => a !== 'open-settings' || onOpenSettings)
                .map((action) => (
                <Fragment key={action}>{buttons[action]}</Fragment>
              ))}
            </div>
          </div>
        </section>

        <aside aria-label="Recording" className="w-72 shrink-0 pt-1 roomy:w-90">
          <h2 className="text-label">Recording</h2>
          <dl className="mt-3 flex flex-col gap-4">
            <Fact label="Length" value={model.facts.length} />
            <Fact label="Your mic" value={model.facts.mic} />
            <Fact label="Computer audio" value={model.facts.computerAudio} />
            <Fact label="Saved to" value={model.facts.savedTo} />
          </dl>
        </aside>
      </div>

      <DeleteMeetingDialog
        title={meeting.title}
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        returnFocusTo={deleteOpener}
        onConfirm={async () => {
          const message = await p.remove()
          if (message === null) onDeleted()
          return message
        }}
      />
    </div>
  )
}
