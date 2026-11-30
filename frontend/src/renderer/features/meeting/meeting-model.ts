import type { MeetingDetail, MeetingError, TrackInfo, TranscriptSegment } from '@api'
import { formatPosition, formatWeekdayTime } from '@/lib/format'

/** The attendees string as a list: names split on commas and new lines, like the backend counts them. */
export function attendeeNames(attendees: string): string[] {
  return attendees
    .split(/[,\n]/)
    .map((n) => n.trim())
    .filter(Boolean)
}

/** True when the attendee is the user, by the name in Settings. Nothing is guessed: no match, no "(you)". */
export function isYou(name: string, yourName: string | null): boolean {
  return yourName !== null && yourName.trim() !== '' && name.trim().toLowerCase() === yourName.trim().toLowerCase()
}

/** Words Whisper heard on all tracks, or `null` when a track has no count yet. */
export function totalWords(tracks: readonly TrackInfo[]): number | null {
  const counts = tracks.map((t) => t.words)
  return counts.length > 0 && counts.every((c): c is number => c !== null) ? counts.reduce((a, b) => a + b, 0) : null
}

/** Seconds of speech on each track, once both are known. */
export function talkSeconds(tracks: readonly TrackInfo[]): { me: number; others: number } | null {
  const me = tracks.find((t) => t.track === 'me')?.talk_s
  const others = tracks.find((t) => t.track === 'others')?.talk_s
  return typeof me === 'number' && typeof others === 'number' && me + others > 0 ? { me, others } : null
}

/** Whether the meeting has a transcript to read, copy or export (the contract's states). */
export function hasTranscript(status: MeetingDetail['status']): boolean {
  return status === 'transcript_ready' || status === 'writing_summary' || status === 'summary_failed' || status === 'done'
}

/** The transcript as text for Copy transcript: one line per segment, "[14:02] Me: ...". */
export function transcriptText(segments: readonly TranscriptSegment[]): string {
  return segments.map((s) => `[${formatPosition(s.start_s)}] ${s.speaker === 'me' ? 'Me' : 'Others'}: ${s.text}`).join('\n')
}

const SAVED = 'Your audio and transcript are saved, so nothing from the meeting is lost.'

/**
 * What a failed summary says: what happened, then what is still safe. With an earlier summary the alert says that
 * summary is unchanged, as in the Regenerate failed frame.
 */
export function summaryFailure(error: MeetingError | null, hasSummary: boolean, now: Date = new Date()): { title: string; body: string } {
  const when = error ? ` (${formatWeekdayTime(error.at, now)})` : ''
  const timeout = typeof error?.details['timeout_s'] === 'number' ? Math.round(error.details['timeout_s'] / 60) : 3
  let reason: string
  switch (error?.code) {
    case 'CLAUDE_TIMEOUT':
      reason = `Claude didn't answer within ${timeout} min${when}.`
      break
    case 'NO_INTERNET':
      reason = `Tala couldn't reach Claude${when}.`
      break
    case 'API_KEY_INVALID':
      reason = `Claude didn't accept the API key${when}.`
      break
    case 'SUMMARY_INTERRUPTED':
      reason = `Tala closed while writing the summary${when}.`
      break
    default:
      // Any other code (a busy Claude, a full disk): say what the backend said.
      reason = error?.message ?? `Claude stopped before it finished${when}.`
  }
  return hasSummary
    ? { title: "Tala couldn't write a new summary", body: `${reason} The summary below is the earlier one, and it hasn't changed.` }
    : { title: "Tala couldn't write the summary", body: `${reason} ${SAVED}` }
}

/** The names of the four files the side panel lists, in order: the tracks, the transcript and the summary. */
export function expectedFiles(meeting: MeetingDetail): { name: string; size: number | null }[] {
  const names = [...meeting.tracks.map((t) => t.file), 'transcript.txt', 'summary.md']
  return names.map((name) => ({ name, size: meeting.files.find((f) => f.name === name)?.size_bytes ?? null }))
}

/** One block of the summary, as the Markdown gives it. */
export type SummaryBlock =
  | { type: 'heading'; text: string }
  | { type: 'paragraph'; text: string }
  | { type: 'list'; items: string[] }
  | { type: 'table'; header: string[]; rows: string[][] }

const cells = (line: string): string[] => line.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map((c) => c.trim())
const isRule = (line: string): boolean => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line)

/**
 * Reads the summary body: `##` headings, paragraphs, `-` lists and one-line-per-row tables. It shows what the
 * Markdown says and nothing else.
 */
export function parseSummary(markdown: string): SummaryBlock[] {
  const blocks: SummaryBlock[] = []
  let paragraph: string[] = []
  const flush = (): void => {
    if (paragraph.length > 0) blocks.push({ type: 'paragraph', text: paragraph.join(' ') })
    paragraph = []
  }
  for (const raw of markdown.split('\n')) {
    const line = raw.trimEnd()
    const heading = /^#{1,6}\s+(.*)$/.exec(line)
    const item = /^\s*[-*]\s+(.*)$/.exec(line)
    if (line.trim() === '') flush()
    else if (heading) {
      flush()
      blocks.push({ type: 'heading', text: heading[1] })
    } else if (item) {
      flush()
      const last = blocks.at(-1)
      if (last?.type === 'list') last.items.push(item[1])
      else blocks.push({ type: 'list', items: [item[1]] })
    } else if (line.trimStart().startsWith('|')) {
      flush()
      const last = blocks.at(-1)
      if (isRule(line)) continue
      if (last?.type === 'table') last.rows.push(cells(line))
      else blocks.push({ type: 'table', header: cells(line), rows: [] })
    } else paragraph.push(line.trim())
  }
  flush()
  return blocks
}
