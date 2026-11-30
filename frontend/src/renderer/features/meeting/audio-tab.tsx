import { Folder, FolderOpen, Gauge, Mic, MonitorSpeaker, Pause, Play, ScrollText, type LucideIcon } from 'lucide-react'
import type { MeetingDetail, PlaybackState, Track, TranscriptSegment } from '@api'
import { Button } from '@/components/ui/button'
import { formatFolder, formatPosition, formatSize } from '@/lib/format'
import { lanesFromTranscript } from '@/lib/lanes'
import { Timeline } from './timeline'

const RATES = [1, 1.25, 1.5, 2] as const
const TRACKS: Record<Track, { title: string; icon: LucideIcon }> = {
  me: { title: 'Your mic', icon: Mic },
  others: { title: 'Computer audio', icon: MonitorSpeaker }
}

/** "1×", "1.25×". */
const rateLabel = (rate: number): string => `${rate}×`

interface AudioTabProps {
  meeting: MeetingDetail
  segments: readonly TranscriptSegment[]
  state: PlaybackState
  onToggle: () => void
  onSeek: (seconds: number) => void
  onRate: (rate: number) => void
  onJumpToTranscript: () => void
  onOpenFolder: () => void
}

/**
 * The Audio tab. It is driven by `AudioPlayback`: Phase 4 plays a clock with no sound, and Phase 5 hands the same
 * screen real audio from the backend. Nothing here knows which.
 */
export function AudioTab({ meeting, segments, state, onToggle, onSeek, onRate, onJumpToTranscript, onOpenFolder }: AudioTabProps) {
  const next = RATES[(RATES.findIndex((r) => r === state.rate) + 1) % RATES.length]
  return (
    <div className="flex flex-col gap-6">
      <section aria-label="Player" className="rounded-lg border bg-card p-6">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <button
            type="button"
            aria-label={state.playing ? 'Pause' : 'Play'}
            className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground hover:bg-(--color-primary-hover) active:bg-(--color-primary-pressed)"
            onClick={onToggle}
          >
            {state.playing ? <Pause className="size-4" aria-hidden="true" /> : <Play className="size-4" aria-hidden="true" />}
          </button>
          <p className="font-code text-mono tabular-nums text-fg-secondary" aria-label={`Position ${formatPosition(state.position_s)} of ${formatPosition(meeting.duration_s)}`}>
            {formatPosition(state.position_s)} / {formatPosition(meeting.duration_s)}
          </p>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Button variant="ghost" onClick={() => onRate(next)}>
              <Gauge aria-hidden="true" />
              {rateLabel(state.rate)} speed
            </Button>
            <Button variant="ghost" onClick={onJumpToTranscript}>
              <ScrollText aria-hidden="true" />
              Jump to transcript
            </Button>
          </div>
        </div>
        <div className="mt-6">
          <Timeline lanes={lanesFromTranscript(segments)} spanS={meeting.duration_s} position={state.position_s} onSeek={onSeek} label="Audio position, on the timeline of who talked" />
        </div>
      </section>

      <ul aria-label="Audio files" className="rounded-lg border bg-card">
        {meeting.tracks.map((t) => {
          const { title, icon: Icon } = TRACKS[t.track]
          return (
            <li key={t.track} className="flex items-center gap-4 border-b px-4 py-3 last:border-b-0">
              <Icon className="size-4 shrink-0 text-fg-secondary" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <p className="text-body font-medium">{title}</p>
                <p className="text-body-sm break-words text-fg-secondary">
                  {t.file}
                  {t.device_name ? ` · ${t.device_name}` : ''}
                </p>
              </div>
              <span className="font-code text-mono tabular-nums text-fg-secondary">{formatPosition(meeting.duration_s)}</span>
              <span className="w-20 shrink-0 text-right text-body tabular-nums text-fg-secondary">{t.size_bytes === null ? '—' : formatSize(t.size_bytes)}</span>
            </li>
          )
        })}
      </ul>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-body-sm text-fg-secondary">
        <Folder className="size-4 shrink-0" aria-hidden="true" />
        <span className="min-w-0 break-words">{formatFolder(meeting.folder_path)}</span>
        <Button variant="ghost" className="text-foreground" onClick={onOpenFolder}>
          <FolderOpen aria-hidden="true" />
          Open folder
        </Button>
      </div>
    </div>
  )
}
