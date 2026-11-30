import { useMemo } from 'react'
import { Mic, RotateCw, Search, TriangleAlert } from 'lucide-react'
import type { MeetingListItem, MeetingsApi } from '@api'
import { Button } from '@/components/ui/button'
import { formatDuration, formatMeetingDate, startOfWeek } from '@/lib/format'
import { InlineAlert } from '@/features/record/inline-alert'
import { SearchField } from './search-field'
import { StatusPill } from './status-pill'
import { useMeetings } from './use-meetings'

interface MeetingsScreenProps {
  api: MeetingsApi
  /** Opens the Record screen. */
  onNewRecording: () => void
  /** A row was opened. The app decides which screen that is (Processing while Tala works or after a failure, otherwise the meeting). */
  onOpenMeeting?: (meeting: MeetingListItem) => void
  /** What the search box starts with (the dev scenarios use it). */
  initialQuery?: string
}

// Hidden between 1100 and 1279 px (full sidebar) and below 1000 px, where the title would shrink to a few letters.
const PEOPLE_HIDDEN = 'max-snug:hidden max-roomy:min-wide:hidden'

const ROW_ACTIONS = { transcript_ready: 'Write summary', summary_failed: 'Retry' } as const

function pluralMeetings(n: number): string {
  return `${n} ${n === 1 ? 'meeting' : 'meetings'}`
}

function subtitle(items: MeetingListItem[] | null, query: string): string {
  if (items === null) return ''
  if (query.trim()) return items.length === 0 ? 'No meetings found' : `${pluralMeetings(items.length)} found`
  if (items.length === 0) return 'No recordings yet'
  const since = startOfWeek().getTime()
  const thisWeek = items.filter((m) => Date.parse(m.started_at) >= since)
  if (thisWeek.length === 0) return 'No meetings this week'
  const seconds = thisWeek.reduce((sum, m) => sum + m.duration_s, 0)
  return `${pluralMeetings(thisWeek.length)} this week · ${formatDuration(seconds)} recorded`
}

function EmptyState({ searching, query, onClear, onNewRecording }: { searching: boolean; query: string; onClear: () => void; onNewRecording: () => void }) {
  const Icon = searching ? Search : Mic
  return (
    <div className="flex flex-col items-center px-6 py-16 text-center">
      <Icon className="size-5 text-fg-secondary" aria-hidden="true" />
      <h2 className="mt-3 min-w-0 max-w-full break-words text-h3">{searching ? `No meetings match “${query.trim()}”` : 'No meetings yet'}</h2>
      <p className="mt-2 text-body text-fg-secondary">
        {searching ? 'Try different words. Search covers titles, notes, summaries and transcripts.' : 'Record your first meeting. The audio, transcript and summary stay on this PC.'}
      </p>
      <Button variant="outline" className="mt-5" onClick={searching ? onClear : onNewRecording}>
        {searching ? null : <Mic aria-hidden="true" />}
        {searching ? 'Show all meetings' : 'Start a recording'}
      </Button>
    </div>
  )
}

export function MeetingsScreen({ api, onNewRecording, onOpenMeeting, initialQuery }: MeetingsScreenProps) {
  const m = useMeetings(api, initialQuery)
  const searching = m.query.trim() !== ''
  const now = useMemo(() => new Date(), [])
  const empty = m.items !== null && m.items.length === 0

  return (
    <div className="h-full overflow-y-auto px-10 py-10">
      <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1 className="text-h1">Meetings</h1>
          <p role="status" className="mt-1 text-body text-fg-secondary tabular-nums">
            {subtitle(m.items, m.query)}
          </p>
        </div>
        <Button className="shrink-0" onClick={onNewRecording}>
          <Mic aria-hidden="true" />
          New recording
        </Button>
      </header>

      <div className="mt-6">
        <SearchField value={m.query} onChange={m.setQuery} />
      </div>

      {m.offline ? (
        <div className="mt-6">
          <InlineAlert
            icon={TriangleAlert}
            title="Tala isn't responding"
            action={
              <Button variant="outline" onClick={m.reload}>
                <RotateCw aria-hidden="true" />
                Try again
              </Button>
            }
          >
            Close Tala and open it again. Your earlier meetings are saved on this PC.
          </InlineAlert>
        </div>
      ) : null}

      {m.actionError ? (
        <div className="mt-6">
          <InlineAlert
            icon={TriangleAlert}
            title="Tala couldn't start the summary"
            action={
              <Button variant="outline" onClick={m.dismissActionError}>
                Close
              </Button>
            }
          >
            {m.actionError}
          </InlineAlert>
        </div>
      ) : null}

      <section aria-label="Meetings" aria-busy={m.items === null && !m.offline} className="mt-6 overflow-hidden rounded-lg border bg-card">
        <table className="w-full table-fixed text-body">
          <colgroup>
            <col />
            <col className="w-40" />
            <col className="w-24" />
            <col className={`w-20 ${PEOPLE_HIDDEN}`} />
            <col className="w-44" />
            <col className="w-40" />
          </colgroup>
          <thead>
            <tr className="h-10 border-b text-left text-body-sm text-fg-muted">
              <th scope="col" className="pl-5 font-normal">
                Title
              </th>
              <th scope="col" className="font-normal">
                Date
              </th>
              <th scope="col" className="px-3 text-right font-normal">
                Length
              </th>
              <th scope="col" className={`px-3 text-right font-normal ${PEOPLE_HIDDEN}`}>
                People
              </th>
              <th scope="col" className="pl-6 font-normal">
                Status
              </th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          {!empty ? (
            <tbody>
              {m.items?.map((item) => {
                const action = item.status === 'transcript_ready' || item.status === 'summary_failed' ? ROW_ACTIONS[item.status] : null
                return (
                  <tr key={item.id} className="relative h-13 border-b border-line-subtle last:border-b-0 hover:bg-accent has-[[data-row-open]:focus-visible]:outline-2 has-[[data-row-open]:focus-visible]:-outline-offset-2 has-[[data-row-open]:focus-visible]:outline-(--color-border-focus)">
                    <td className="pr-4 pl-5">
                      <button
                        type="button"
                        data-row-open
                        title={item.title}
                        className="block w-full truncate text-left font-medium outline-none after:absolute after:inset-0"
                        onClick={() => onOpenMeeting?.(item)}
                      >
                        {item.title}
                      </button>
                    </td>
                    <td className="truncate whitespace-nowrap text-fg-secondary tabular-nums">{formatMeetingDate(item.started_at, now)}</td>
                    <td className="px-3 text-right whitespace-nowrap text-fg-secondary tabular-nums">{item.duration_s > 0 ? formatDuration(item.duration_s) : '—'}</td>
                    <td className={`px-3 text-right text-fg-secondary tabular-nums ${PEOPLE_HIDDEN}`}>{item.attendee_count > 0 ? item.attendee_count : '—'}</td>
                    <td className="pl-6">
                      <StatusPill status={item.status} />
                    </td>
                    <td className="pr-5 text-right">
                      {action ? (
                        <Button
                          variant="ghost"
                          className="relative"
                          aria-label={`${action}: ${item.title}`}
                          onClick={() => void m.requestSummary(item.id)}
                        >
                          {action}
                        </Button>
                      ) : null}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          ) : null}
        </table>
        {empty ? <EmptyState searching={searching} query={m.query} onClear={() => m.setQuery('')} onNewRecording={onNewRecording} /> : null}
      </section>
    </div>
  )
}
