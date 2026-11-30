import { useMemo, useState } from 'react'
import { RotateCw, Search, TriangleAlert } from 'lucide-react'
import type { MeetingDetail, TranscriptSegment } from '@api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { InlineAlert } from '@/features/record/inline-alert'
import { formatPosition } from '@/lib/format'
import { lanesFromTranscript } from '@/lib/lanes'
import { cn } from '@/lib/utils'
import type { TranscriptLoad } from './use-meeting'
import { Timeline } from './timeline'

type Filter = 'all' | 'me' | 'others'

interface TranscriptTabProps {
  meeting: MeetingDetail
  segments: readonly TranscriptSegment[]
  load: TranscriptLoad
  position: number
  onSeek: (seconds: number) => void
  onRetry: () => void
}

/** The Transcript tab: a search box, the Me/Others filter with counts, the timeline and one row per line. */
export function TranscriptTab({ meeting, segments, load, position, onSeek, onRetry }: TranscriptTabProps) {
  const [filter, setFilter] = useState<Filter>('all')
  const [query, setQuery] = useState('')
  const counts = useMemo(() => ({ all: segments.length, me: segments.filter((s) => s.speaker === 'me').length, others: segments.filter((s) => s.speaker === 'others').length }), [segments])
  const lanes = useMemo(() => lanesFromTranscript(segments), [segments])
  const words = query.trim().toLowerCase()
  const shown = useMemo(
    () => segments.filter((s) => (filter === 'all' || s.speaker === filter) && (words === '' || s.text.toLowerCase().includes(words))),
    [segments, filter, words]
  )

  if (load === 'error') {
    return (
      <InlineAlert
        icon={TriangleAlert}
        title="Tala couldn't load the transcript"
        action={
          <Button variant="outline" onClick={onRetry}>
            <RotateCw aria-hidden="true" />
            Try again
          </Button>
        }
      >
        The transcript is saved on this PC. Try again in a moment.
      </InlineAlert>
    )
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3">
        <div role="search" className="relative w-full max-w-85">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-secondary" aria-hidden="true" />
          <Input
            type="search"
            autoComplete="off"
            spellCheck={false}
            name="q" aria-label="Search this transcript"
            placeholder="Search this transcript"
            value={query}
            className="h-8 pl-9 [&::-webkit-search-cancel-button]:hidden"
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <ToggleGroup type="single" aria-label="Show lines from" value={filter} onValueChange={(v) => v && setFilter(v as Filter)}>
          <ToggleGroupItem value="all">All · {counts.all}</ToggleGroupItem>
          <ToggleGroupItem value="me">Me · {counts.me}</ToggleGroupItem>
          <ToggleGroupItem value="others">Others · {counts.others}</ToggleGroupItem>
        </ToggleGroup>
      </div>

      <section aria-label="Transcript" aria-busy={load === 'loading'} className="mt-4 rounded-lg border bg-card p-6">
        <Timeline lanes={lanes} spanS={meeting.duration_s} position={position} onSeek={onSeek} label="Audio position, on the timeline of who talked" />
        <div className="mt-6 border-t pt-2">
          {load === 'loading' ? <p className="py-6 text-body text-fg-secondary">Loading the transcript…</p> : null}
          {load === 'ready' && shown.length === 0 ? (
            <p className="py-6 text-body text-fg-secondary">{segments.length === 0 ? 'Tala found no words in this meeting.' : `No lines match “${query.trim()}”.`}</p>
          ) : null}
          <ol>
            {shown.map((s, i) => (
              <li key={`${i}-${s.speaker}-${s.start_s}`} className="grid grid-cols-[4rem_5rem_minmax(0,1fr)] items-baseline gap-x-4 py-1 roomy:gap-x-6">
                <button
                  type="button"
                  aria-label={`Go to ${formatPosition(s.start_s)} in the audio`}
                  className="h-8 rounded-sm text-left font-code text-mono tabular-nums text-fg-secondary hover:text-foreground"
                  onClick={() => onSeek(s.start_s)}
                >
                  {formatPosition(s.start_s)}
                </button>
                <span className={cn('text-label', s.speaker === 'me' ? 'text-me' : 'text-others')}>{s.speaker === 'me' ? 'Me' : 'Others'}</span>
                <span className="break-words text-body-lg">{s.text}</span>
              </li>
            ))}
          </ol>
        </div>
      </section>
    </div>
  )
}
