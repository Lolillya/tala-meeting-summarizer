import type { MeetingDetail, TranscriptSegment } from '../meeting-types'
import type { MeetingStatus } from '../meetings-types'
import type { MeetingError, TrackInfo } from '../processing-types'
import type { Track } from '../types'

/** What a fake needs to know about a meeting to build its detail. */
export interface MeetingBase {
  id: string
  title: string
  started_at: string
  duration_s: number
  attendees: string
  notes: string
  status: MeetingStatus
  /** Bytes per track. */
  audio_bytes?: number
  transcript_bytes?: number
  /** When the earlier summary was written, and when a failure happened. */
  summary_written_at?: string
  failed_at?: string
}

export type DetailKind = 'ready' | 'done' | 'failed' | 'regen_failed'

export const FOLDER_ROOT = 'C:\\Users\\maria\\Documents\\Meeting Notes'
export const MIC = 'Microphone Array (Realtek)'
export const SPEAKERS = 'Speakers (Realtek)'
export const WORDS: Record<Track, number> = { me: 1812, others: 2406 }
const BYTES_PER_SECOND = 33_405
const pad = (n: number): string => String(n).padStart(2, '0')

export const SUMMARY_MARKDOWN = `## Overview
The team agreed to ship offline recording in the 2.4 release on 9 December. The consent wording needs legal sign-off first. Transcript export moves to the next sprint so the import bug can be fixed before it.

## Key decisions
- Offline recording ships in 2.4 (release on 9 December).
- Transcript export moves to sprint 49.
- The consent checkbox stays mandatory, with no “remember my choice”.

## Action items
| Action | Owner | Due |
| --- | --- | --- |
| Confirm the consent wording with legal | Ken Ito | Fri 27 Nov |
| Fix the import bug that blocks export | Priya Nair | Not stated |
| Write the 2.4 release notes | Unassigned | Not stated |

## Open questions and risks
- Should offline mode have its own consent text? Nobody answered.
- Legal sign-off on the consent wording could move the 9 December date.

## Discussion notes
- **14:02** Consent wording. Legal wants the line to say the recording stays on this computer.
- **15:03** Export moves to the next sprint. The import bug comes first.
- **15:20** Release notes. Nobody has taken them yet.
`

/** Rows of the Action items table that have no owner or no due date, counted once each (the contract's rule). */
export function countMissing(markdown: string): number {
  return markdown.split('\n').filter((line) => {
    const cells = line.split('|').map((c) => c.trim()).filter(Boolean)
    return cells.length === 3 && (cells[1] === 'Unassigned' || cells[2] === 'Not stated')
  }).length
}

/** "2026-11-24 1000 Weekly product sync": the meeting folder's name (and the export's file name). */
export function folderName(startedAt: string, title: string): string {
  const d = new Date(startedAt)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}${pad(d.getMinutes())} ${title}`
}

export const countPeople = (attendees: string): number => attendees.split(/[,\n]/).filter((n) => n.trim() !== '').length

function tracks(base: MeetingBase): TrackInfo[] {
  const size = base.audio_bytes ?? Math.round(base.duration_s * BYTES_PER_SECOND)
  const me = Math.round(base.duration_s * 0.44)
  return (['me', 'others'] as const).map((track) => ({
    track,
    file: track === 'me' ? 'mic.wav' : 'computer.wav',
    device_name: track === 'me' ? MIC : SPEAKERS,
    size_bytes: size,
    state: 'done',
    percent: 100,
    words: WORDS[track],
    talk_s: track === 'me' ? me : Math.round(base.duration_s * 0.56)
  }))
}

/** A clock time on the day of `startedAt`, as ISO. */
const plusMinutes = (iso: string, minutes: number): string => new Date(Date.parse(iso) + minutes * 60_000).toISOString()

export function buildDetail(kind: DetailKind, base: MeetingBase, folderRoot: string = FOLDER_ROOT): MeetingDetail {
  const summary = kind === 'done' || kind === 'regen_failed'
  const t = tracks(base)
  const files = [
    ...t.map((x) => ({ name: x.file, size_bytes: x.size_bytes ?? 0 })),
    { name: 'transcript.txt', size_bytes: base.transcript_bytes ?? 41_984 },
    ...(summary ? [{ name: 'summary.md', size_bytes: 6_144 }] : [])
  ]
  const failedAt = base.failed_at ?? plusMinutes(base.started_at, Math.round(base.duration_s / 60) + 6)
  const error: MeetingError | null =
    kind === 'failed' || kind === 'regen_failed'
      ? {
          code: 'CLAUDE_TIMEOUT',
          message: "Claude didn't answer within 3 min. Your audio and transcript are saved, so nothing from the meeting is lost.",
          at: failedAt,
          details: { timeout_s: 180 }
        }
      : null
  const status: MeetingStatus = kind === 'failed' || kind === 'regen_failed' ? 'summary_failed' : kind === 'done' ? 'done' : base.status
  return {
    id: base.id,
    title: base.title,
    started_at: base.started_at,
    ended_at: new Date(Date.parse(base.started_at) + base.duration_s * 1000).toISOString(),
    duration_s: base.duration_s,
    attendees: base.attendees,
    attendee_count: countPeople(base.attendees),
    notes: base.notes,
    consent_confirmed_at: base.started_at,
    status,
    error,
    active_job_id: null,
    folder_path: `${folderRoot}\\${folderName(base.started_at, base.title)}`,
    tracks: t,
    files,
    transcript_whisper_model: 'small',
    has_summary: summary,
    summary_markdown: summary ? SUMMARY_MARKDOWN : null,
    summary_model: summary ? 'claude-sonnet-5-5' : null,
    summary_model_label: summary ? 'Claude Sonnet 5.5' : null,
    summary_written_at: summary ? (base.summary_written_at ?? plusMinutes(base.started_at, Math.round(base.duration_s / 60) + 2)) : null,
    actions_missing_owner_or_due: summary ? countMissing(SUMMARY_MARKDOWN) : null
  }
}

const ME_LINES = [
  "Let's talk about the consent wording before we lock 2.4.",
  "That's true today, so we can say it plainly. Ken, can you confirm with them by Friday?",
  "Good question. Let's leave that open for now and come back to it.",
  'Yes. The import bug comes first, then export.',
  "Nobody yet. Let's leave it unassigned for now.",
  'Can we agree the checkbox stays mandatory?',
  'I will send the notes after this call.',
  'Priya, how big is the import bug?'
]
const OTHERS_LINES = [
  'Legal wants the line to say the recording stays on this computer.',
  "Yes, I'll send it to them this afternoon.",
  'Should offline mode have its own consent text?',
  'So export moves to the next sprint?',
  "Before we wrap up, who's writing the release notes?",
  'It blocks export for anyone with a large file.',
  'I can look at it tomorrow morning.',
  'The date still works if legal answers this week.'
]

/**
 * A transcript of 214 segments (96 from Me, 118 from Others, like the design), spread over the meeting's length in
 * 44 turns that alternate between the two. Deterministic, so screenshots and tests are steady.
 */
export function buildTranscript(durationS: number): TranscriptSegment[] {
  // Me: 8 turns of 5 lines and 14 of 4 (96). Others: 8 turns of 6 and 14 of 5 (118).
  const meTurns = [...Array<number>(8).fill(5), ...Array<number>(14).fill(4)]
  const othersTurns = [...Array<number>(8).fill(6), ...Array<number>(14).fill(5)]
  const pair = Math.max(1, durationS - 10) / meTurns.length
  // How much of its half of the pair each turn fills, so the lanes show blocks of different lengths.
  const fill = [0.7, 0.3, 0.5, 0.2, 0.6, 0.4]
  const segments: TranscriptSegment[] = []
  let meSoFar = 0
  let othersSoFar = 0
  meTurns.forEach((meSize, turn) => {
    ;([['me', meSize], ['others', othersTurns[turn]]] as const).forEach(([speaker, size], half) => {
      const origin = turn * pair + (half * pair) / 2
      const length = (pair / 2) * 1.2 * fill[(turn + half * 2) % fill.length]
      const gap = length / size
      const lines = speaker === 'me' ? ME_LINES : OTHERS_LINES
      for (let k = 0; k < size; k++) {
        const start = Math.round((origin + k * gap) * 10) / 10
        const text = lines[(speaker === 'me' ? meSoFar++ : othersSoFar++) % lines.length]
        segments.push({ start_s: start, end_s: Math.round((start + Math.min(gap * 0.8, 8)) * 10) / 10, speaker, text })
      }
    })
  })
  return segments
}
