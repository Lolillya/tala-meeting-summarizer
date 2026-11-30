import type { ReactNode } from 'react'
import { CircleX, Info, Pen, RotateCw, ScrollText, TriangleAlert } from 'lucide-react'
import type { MeetingDetail } from '@api'
import { Button } from '@/components/ui/button'
import { formatMeetingDate, formatWords } from '@/lib/format'
import { InlineAlert } from '@/features/record/inline-alert'
import { summaryFailure, totalWords } from './meeting-model'
import { SummaryBody } from './summary-body'
import type { SummaryError } from './use-meeting'

interface SummaryTabProps {
  meeting: MeetingDetail
  /** The model Generate summary will use, from Settings, when it's known. */
  modelLabel: string | null
  busy: boolean
  /** A summary request the backend refused (no API key, say). */
  requestError: SummaryError | null
  onDismissRequestError: () => void
  onGenerate: () => void
  onReadTranscript: () => void
  onOpenSettings?: () => void
}

function Card({ children, label }: { children: ReactNode; label: string }) {
  return (
    <section aria-label={label} className="min-w-0 rounded-lg border bg-card p-6 roomy:p-8">
      {children}
    </section>
  )
}

function InfoNote({ children }: { children: ReactNode }) {
  return (
    <p className="flex gap-3 rounded-md bg-secondary px-4 py-3 text-body-sm text-fg-secondary">
      <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{children}</span>
    </p>
  )
}

/** Transcript ready: Tala waits. Nothing is sent to Claude until the user presses Generate summary. */
function ReadyCard({ meeting, modelLabel, busy, onGenerate, onReadTranscript }: Pick<SummaryTabProps, 'meeting' | 'modelLabel' | 'busy' | 'onGenerate' | 'onReadTranscript'>) {
  const words = totalWords(meeting.tracks)
  return (
    <Card label="Meeting summary">
      <h2 className="text-h3">Meeting summary</h2>
      <p className="mt-4 text-body-lg text-fg-secondary">The transcript is ready. Generate the summary when you want it. Tala will write:</p>
      <ul className="mt-4 flex list-disc flex-col gap-2 pl-5 text-body-lg marker:text-fg-muted">
        <li>A short summary of the meeting</li>
        <li>Key decisions</li>
        <li>Action items, with owner and due date when someone said them</li>
        <li>Open questions nobody answered</li>
      </ul>
      <p className="mt-6 flex gap-3 rounded-md bg-secondary px-4 py-3 text-body-sm text-fg-secondary">
        <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span className="tabular-nums">
          {words === null ? 'Tala sends the transcript text to Claude.' : `Tala sends the transcript text (${formatWords(words)}) to Claude.`} The audio stays on this PC.
        </span>
      </p>
      <div className="mt-6 flex flex-wrap items-center gap-x-3 gap-y-2">
        <Button size="lg" disabled={busy} onClick={onGenerate}>
          <Pen aria-hidden="true" />
          Generate summary
        </Button>
        <Button variant="ghost" size="lg" onClick={onReadTranscript}>
          <ScrollText aria-hidden="true" />
          Read the transcript first
        </Button>
      </div>
      {modelLabel ? <p className="mt-4 text-caption text-fg-secondary">Uses {modelLabel}. You can change the model in Settings.</p> : null}
    </Card>
  )
}

function Failure({ meeting, busy, onTryAgain, onReadTranscript, onOpenSettings }: { meeting: MeetingDetail; busy: boolean; onTryAgain: () => void; onReadTranscript?: () => void; onOpenSettings?: () => void }) {
  const { title, body } = summaryFailure(meeting.error, meeting.has_summary)
  return (
    <>
      <InlineAlert
        tone="danger"
        icon={CircleX}
        title={title}
        action={
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" disabled={busy} onClick={onTryAgain}>
              <RotateCw aria-hidden="true" />
              Try again
            </Button>
            {onReadTranscript ? (
              <Button variant="ghost" onClick={onReadTranscript}>
                Read the transcript
              </Button>
            ) : null}
          </div>
        }
      >
        {body}
      </InlineAlert>
      {meeting.has_summary ? null : (
        <div className="mt-6 border-t pt-6">
          <h2 className="text-body text-fg-secondary">If it fails again</h2>
          <ul className="mt-4 flex list-disc flex-col gap-3 pl-5 text-body marker:text-fg-muted">
            <li>Check that this PC is online.</li>
            <li>
              Confirm the API key shows as Found in{' '}
              {onOpenSettings ? (
                <button type="button" className="inline-flex min-h-8 items-center rounded-sm align-middle text-(--color-accent-text) underline underline-offset-2" onClick={onOpenSettings}>
                  Settings
                </button>
              ) : (
                'Settings'
              )}
            </li>
            <li>Wait a minute and try again. Claude may be busy.</li>
          </ul>
        </div>
      )}
    </>
  )
}

/** The Summary tab in each of its states: Transcript ready, Done, Summary failed (with and without an earlier summary). */
export function SummaryTab(props: SummaryTabProps) {
  const { meeting, busy, requestError, onDismissRequestError, onGenerate, onReadTranscript, onOpenSettings } = props
  const failed = meeting.status === 'summary_failed'
  const missing = meeting.actions_missing_owner_or_due ?? 0
  const written = meeting.summary_written_at ? formatMeetingDate(meeting.summary_written_at) : null

  const alert = requestError ? (
    <div className="mb-6">
      <InlineAlert
        icon={TriangleAlert}
        title={requestError.code === 'API_KEY_MISSING' ? 'Tala needs your Claude API key' : "Tala couldn't start the summary"}
        action={
          <Button variant="outline" onClick={onDismissRequestError}>
            Close
          </Button>
        }
      >
        {requestError.message}
      </InlineAlert>
    </div>
  ) : null

  if (!meeting.has_summary && !failed) {
    return (
      <>
        {alert}
        <ReadyCard meeting={meeting} modelLabel={props.modelLabel} busy={busy} onGenerate={onGenerate} onReadTranscript={onReadTranscript} />
      </>
    )
  }

  if (!meeting.has_summary) {
    return (
      <>
        {alert}
        <Card label="Summary">
          <Failure meeting={meeting} busy={busy} onTryAgain={onGenerate} onReadTranscript={onReadTranscript} onOpenSettings={onOpenSettings} />
        </Card>
      </>
    )
  }

  return (
    <>
      {alert}
      <Card label="Summary">
        {failed ? (
          <div className="mb-6">
            <Failure meeting={meeting} busy={busy} onTryAgain={onGenerate} />
          </div>
        ) : null}
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <p className="text-caption text-fg-secondary">
            {failed ? 'Earlier summary · ' : ''}
            Written by {meeting.summary_model_label ?? 'Claude'}
            {written ? ` · ${written}` : ''}
          </p>
          {/* After a failed Regenerate, the alert's Try again replaces this button. */}
          {failed ? null : (
            <Button variant="ghost" disabled={busy} onClick={onGenerate}>
              <RotateCw aria-hidden="true" />
              Regenerate summary
            </Button>
          )}
        </div>
        {missing > 0 ? (
          <div className="mt-6">
            <InfoNote>
              {missing} action {missing === 1 ? 'item has' : 'items have'} no owner or due date in the conversation. Tala left them blank instead of guessing.
            </InfoNote>
          </div>
        ) : null}
        <div className="mt-6">
          <SummaryBody markdown={meeting.summary_markdown ?? ''} />
        </div>
      </Card>
    </>
  )
}
