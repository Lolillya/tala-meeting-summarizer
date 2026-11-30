import type { ReactNode } from 'react'
import { FolderOpen } from 'lucide-react'
import type { MeetingDetail, TranscriptSegment } from '@api'
import { Button } from '@/components/ui/button'
import { formatDuration, formatPercent, formatSize, formatWords } from '@/lib/format'
import { lanesFromTranscript } from '@/lib/lanes'
import { cn } from '@/lib/utils'
import { attendeeNames, expectedFiles, isYou, talkSeconds, totalWords } from './meeting-model'
import { Timeline } from './timeline'

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h2 className="text-body font-medium text-fg-secondary">{title}</h2>
      <div className="mt-3">{children}</div>
    </section>
  )
}

function Row({ label, value, className, muted }: { label: string; value: string; className?: string; muted?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1">
      <dt className={cn('min-w-0 break-words', className ?? (muted ? 'text-fg-muted' : 'text-body'))}>{label}</dt>
      <dd className={cn('shrink-0 whitespace-nowrap tabular-nums', muted ? 'text-fg-muted' : 'text-fg-secondary')}>{value}</dd>
    </div>
  )
}

interface MeetingSidebarProps {
  meeting: MeetingDetail
  segments: readonly TranscriptSegment[]
  yourName: string | null
  onOpenFolder: () => void
}

/** The side panel. Which sections show follows the design for each state: counts before a summary, the "Who talked" lanes after. */
export function MeetingSidebar({ meeting, segments, yourName, onOpenFolder }: MeetingSidebarProps) {
  const { tracks } = meeting
  const waiting = !meeting.has_summary && meeting.status === 'transcript_ready'
  const showFiles = meeting.has_summary || meeting.status === 'summary_failed'
  const talk = talkSeconds(tracks)
  const total = totalWords(tracks)
  const names = attendeeNames(meeting.attendees)
  const wordsOf = (track: 'me' | 'others'): number | null => tracks.find((t) => t.track === track)?.words ?? null

  return (
    <aside aria-label="Meeting details" className="flex min-w-0 flex-col gap-6">
      {waiting ? (
        <Section title="Transcript">
          <dl>
            <Row label="Me" className="text-label text-me" value={wordsOf('me') === null ? '—' : formatWords(wordsOf('me') ?? 0)} />
            <Row label="Others" className="text-label text-others" value={wordsOf('others') === null ? '—' : formatWords(wordsOf('others') ?? 0)} />
            <Row label="Total" className="text-body text-fg-secondary" value={total === null ? '—' : formatWords(total)} />
            <Row label="Length" className="text-body text-fg-secondary" value={formatDuration(meeting.duration_s)} />
          </dl>
        </Section>
      ) : null}

      {meeting.has_summary ? (
        <Section title="Who talked">
          <Timeline compact lanes={lanesFromTranscript(segments)} spanS={meeting.duration_s} label="Who talked, one lane for Me and one for Others" />
          {talk ? (
            <p className="mt-3 text-caption text-fg-secondary tabular-nums">
              Me {formatPercent(talk.me, talk.me + talk.others)} · Others {formatPercent(talk.others, talk.me + talk.others)} of talk time
            </p>
          ) : null}
        </Section>
      ) : null}

      {names.length > 0 ? (
        <Section title="Attendees">
          <ul className="flex flex-col">
            {names.map((name, i) => (
              <li key={`${name}-${i}`} className="py-1 break-words">
                {name}
                {isYou(name, yourName) ? ' (you)' : ''}
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {showFiles ? (
        <Section title="Files">
          <dl>
            {expectedFiles(meeting).map((f) => (
              <Row key={f.name} label={f.name} value={f.size === null ? '—' : formatSize(f.size)} muted={f.size === null} />
            ))}
          </dl>
          <Button variant="ghost" className="mt-1 -ml-3" onClick={onOpenFolder}>
            <FolderOpen aria-hidden="true" />
            Open folder
          </Button>
        </Section>
      ) : null}

      {meeting.has_summary ? (
        <section>
          <h2 className="text-body font-medium text-fg-secondary">Made with</h2>
          <p className="mt-3 text-caption text-fg-secondary">
            Transcribed on this PC{meeting.transcript_whisper_model ? ` with Whisper ${meeting.transcript_whisper_model}` : ''}.
            {meeting.summary_model_label ? ` Summary by ${meeting.summary_model_label}.` : ''}
          </p>
        </section>
      ) : null}
    </aside>
  )
}
