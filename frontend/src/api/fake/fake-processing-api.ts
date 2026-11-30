import type { ProcessingApi } from '../processing-api'
import type { ProcessingScenario } from '../processing-scenarios'
import type { Job, JobTrack, MeetingError, ProcessingEvent, ProcessingMeeting, TrackInfo, TranscribeRequest } from '../processing-types'
import type { MeetingStatus } from '../meetings-types'
import { ApiError, type Track } from '../types'

const TICK_MS = 700
const STEP_PERCENT = 10
const MERGE_TICKS = 1
const SUMMARY_MS = 4000
const WORDS: Record<Track, number> = { me: 1812, others: 2406 }
const FOLDER = 'C:\\Users\\maria\\Documents\\Meeting Notes\\2026-11-28 1530 Budget check-in'
const MIC = 'Microphone Array (Realtek)'
const SPEAKERS = 'Speakers (Realtek)'

/** What the fake needs to know about a meeting that another fake (the list, or Record) already made. */
export interface KnownMeeting {
  title: string
  started_at: string
  duration_s: number
  attendees?: string
  status: MeetingStatus
}

/** Lets the Processing fake follow the list and Record fakes. `remove` is how Delete reaches the list. */
export interface MeetingSource {
  find(id: string): Promise<KnownMeeting | undefined>
  remove(id: string): Promise<void>
}

/**
 * `startSummary` is the Meeting screen's Generate summary reaching a meeting this fake owns. It is not on
 * `ProcessingApi` on purpose: Processing itself never writes a summary.
 */
export type FakeProcessingApi = ProcessingApi & { dispose: () => void; startSummary: (id: string) => void }

type Kind =
  | 'transcribing'
  | 'transcribing_fresh'
  | 'writing_summary'
  | 'failed'
  | 'silent'
  | 'no_speech'
  | 'recording_interrupted'
  | 'recording_lost'
  | 'transcription_interrupted'
  | 'disk_full'
  | 'known'

interface Entry {
  meeting: ProcessingMeeting
  job: Job | null
}

const apiError = (status: number, code: string, message: string, details: Record<string, unknown> = {}): ApiError =>
  new ApiError(status, { code, message, details })

function track(t: Track, state: TrackInfo['state'], percent: number, words: number | null): TrackInfo {
  return {
    track: t,
    file: t === 'me' ? 'mic.wav' : 'computer.wav',
    device_name: t === 'me' ? MIC : SPEAKERS,
    size_bytes: 42_000_000,
    state,
    percent,
    words,
    talk_s: null
  }
}

const done = (t: Track): TrackInfo => track(t, 'done', 100, WORDS[t])
const jobTrack = ({ track: t, state, percent, words }: TrackInfo): JobTrack => ({ track: t, state, percent, words })
const progressOf = (tracks: TrackInfo[]): number => (tracks.length === 0 ? 0 : Math.round(tracks.reduce((sum, t) => sum + t.percent, 0) / tracks.length))

let counter = 0
const nextJobId = (): string => `job_${(++counter).toString(16).padStart(32, '0')}`

/** The design meeting: Budget check-in, today 15:30 to 15:52, three people. */
function designMeeting(id: string, now: Date, known?: KnownMeeting): ProcessingMeeting {
  const start = known ? new Date(known.started_at) : new Date(now)
  if (!known) start.setHours(15, 30, 0, 0)
  const durationS = known ? known.duration_s : 22 * 60
  return {
    id,
    title: known?.title ?? 'Budget check-in',
    started_at: start.toISOString(),
    ended_at: durationS > 0 ? new Date(start.getTime() + durationS * 1000).toISOString() : null,
    duration_s: durationS,
    attendees: known?.attendees ?? 'Maria Santos, Ken Ito, Leo Park',
    status: 'transcribing',
    error: null,
    active_job_id: null,
    folder_path: FOLDER,
    tracks: [track('me', 'pending', 0, null), track('others', 'pending', 0, null)]
  }
}

function jobOf(meeting: ProcessingMeeting, kind: 'transcribe' | 'summary'): Job {
  const transcribe = kind === 'transcribe'
  return {
    id: nextJobId(),
    kind,
    meeting_id: meeting.id,
    state: 'running',
    stage: transcribe ? 'transcribing' : 'writing_summary',
    percent: transcribe ? progressOf(meeting.tracks) : null,
    tracks: transcribe ? meeting.tracks.map(jobTrack) : null,
    whisper_model: transcribe ? 'small' : null,
    message: null,
    error: null,
    created_at: meeting.ended_at ?? meeting.started_at,
    started_at: meeting.ended_at ?? meeting.started_at,
    finished_at: null
  }
}

function failed(meeting: ProcessingMeeting, code: string, message: string, details: Record<string, unknown>): Entry {
  const err: MeetingError = { code, message, at: meeting.ended_at ?? meeting.started_at, details }
  return { job: null, meeting: { ...meeting, status: 'transcription_failed', error: err } }
}

function withJob(meeting: ProcessingMeeting, kind: 'transcribe' | 'summary'): Entry {
  const job = jobOf(meeting, kind)
  return { meeting: { ...meeting, active_job_id: job.id }, job }
}

/** The first frame of a scenario, as a meeting plus its running job (if any). */
function build(kind: Kind, id: string, now: Date, known?: KnownMeeting): Entry {
  const base = designMeeting(id, now, known)
  const tracks = (...t: TrackInfo[]): ProcessingMeeting => ({ ...base, tracks: t })
  switch (kind) {
    case 'transcribing':
      // The design frame: your mic done, computer audio 60% in.
      return withJob(tracks(done('me'), track('others', 'running', 60, null)), 'transcribe')
    case 'transcribing_fresh':
      // A recording nobody has transcribed yet starts at the beginning.
      return withJob(base, 'transcribe')
    case 'writing_summary':
      return withJob({ ...tracks(done('me'), done('others')), status: 'writing_summary' }, 'summary')
    case 'failed':
      return failed(tracks(done('me'), track('others', 'failed', 41, null)), 'WHISPER_OUT_OF_MEMORY', 'Whisper ran out of memory on this PC. Your audio is saved, so nothing from the meeting is lost.', {
        track: 'others',
        percent: 41,
        whisper_model: 'small'
      })
    case 'transcription_interrupted':
      return failed(tracks(done('me'), track('others', 'failed', 41, null)), 'TRANSCRIPTION_INTERRUPTED', 'Tala closed while transcribing. Your audio is saved, so nothing from the meeting is lost.', {
        track: 'others',
        percent: 41
      })
    case 'silent':
      return failed(tracks(track('me', 'silent', 0, null), track('others', 'silent', 0, null)), 'SILENT_RECORDING', "Tala found no sound on either track, so there's nothing to transcribe.", {})
    case 'no_speech':
      return failed(tracks(track('me', 'done', 100, 0), track('others', 'done', 100, 0)), 'NO_SPEECH', 'Tala heard sound but no words.', {})
    case 'recording_interrupted': {
      const ended = new Date(new Date(base.started_at).getTime() + 14 * 60_000).toISOString()
      return failed({ ...base, duration_s: 14 * 60, ended_at: ended }, 'RECORDING_INTERRUPTED', 'Tala or Windows closed during the recording. The audio up to that point is saved.', { recorded_s: 14 * 60 })
    }
    case 'recording_lost':
      return failed({ ...base, duration_s: 0, ended_at: null, tracks: [] }, 'RECORDING_INTERRUPTED', 'Tala or Windows closed before any audio was saved.', { recorded_s: 0 })
    case 'disk_full':
      return failed(base, 'DISK_FULL', 'The disk filled up while Tala was saving. Your audio files are kept.', { free_bytes: 300 * 1024 ** 2 })
    case 'known':
      // A meeting the list knows in a state with no job: Transcript ready, Done or Summary failed.
      return { job: null, meeting: { ...tracks(done('me'), done('others')), status: known?.status ?? 'transcript_ready' } }
  }
}

function kindFor(scenario: ProcessingScenario | 'auto', known?: KnownMeeting): Kind {
  switch (scenario) {
    case 'processing-transcribing':
    case 'processing-transcribing-live':
    case 'processing-transcribing-disk-full':
      return 'transcribing'
    case 'processing-writing-summary':
    case 'processing-writing-summary-live':
      return 'writing_summary'
    case 'processing-failed':
    case 'processing-offline':
      return 'failed'
    case 'processing-failed-silent':
      return 'silent'
    case 'processing-failed-no-speech':
      return 'no_speech'
    case 'processing-failed-recording-interrupted':
      return 'recording_interrupted'
    case 'processing-failed-recording-lost':
      return 'recording_lost'
    case 'processing-failed-transcription-interrupted':
      return 'transcription_interrupted'
    case 'processing-failed-disk-full':
      return 'disk_full'
    case 'auto':
      // Follow the list. A meeting nobody has heard of (one that was just recorded) transcribes from the start.
      if (!known || known.status === 'stopping') return 'transcribing_fresh'
      if (known.status === 'transcribing') return 'transcribing'
      if (known.status === 'writing_summary') return 'writing_summary'
      if (known.status === 'transcription_failed') return 'failed'
      return 'known'
  }
}

const RUNS_TO_THE_END = new Set<ProcessingScenario | 'auto'>(['processing-transcribing-live', 'processing-writing-summary-live', 'auto'])

/**
 * An in-memory ProcessingApi that follows docs/api-contract.md and plays job events on timers. `scenario` picks
 * the state each meeting opens in. The ones ending in "-live", and `auto` (which follows the other fakes), run to
 * the end; the others hold the frame so it can be compared with the design.
 * It has no summary route: a finished transcript leaves the meeting on Transcript ready.
 */
export function createFakeProcessingApi(scenario: ProcessingScenario | 'auto', source?: MeetingSource, now: Date = new Date()): FakeProcessingApi {
  const entries = new Map<string, Entry>()
  // One open per meeting, even when two reads arrive together (React StrictMode runs effects twice).
  const opening = new Map<string, Promise<Entry>>()
  const jobs = new Map<string, Job>()
  const listeners = new Set<(event: ProcessingEvent) => void>()
  const timers = new Set<ReturnType<typeof setTimeout>>()

  const emit = (event: ProcessingEvent): void => listeners.forEach((l) => l(event))
  const later = (ms: number, fn: () => void): void => {
    const t = setTimeout(() => {
      timers.delete(t)
      fn()
    }, ms)
    timers.add(t)
  }

  function publish(id: string, entry: Entry): void {
    entries.set(id, entry)
    if (entry.job) {
      jobs.set(entry.job.id, entry.job)
      emit({ type: 'job.progress', data: entry.job })
    }
  }

  function finish(id: string, status: MeetingStatus): void {
    const entry = entries.get(id)
    if (!entry?.job) return
    const job: Job = { ...entry.job, state: 'done', percent: entry.job.kind === 'summary' ? null : 100, finished_at: new Date().toISOString() }
    jobs.set(job.id, job)
    entries.set(id, { meeting: { ...entry.meeting, status, active_job_id: null }, job: null })
    emit({ type: 'job.done', data: { job_id: job.id, kind: job.kind, meeting_id: id, status } })
    emit({ type: 'meeting.updated', data: { meeting_id: id, status } })
  }

  // One step of a transcribe job: the first track that isn't done moves on, then the merge, then Transcript ready.
  function stepTranscribe(id: string, merged = 0): void {
    const entry = entries.get(id)
    if (!entry?.job || entry.job.kind !== 'transcribe') return
    const open = entry.meeting.tracks.find((t) => t.state !== 'done' && t.state !== 'silent')
    if (!open) {
      if (merged < MERGE_TICKS) {
        publish(id, { ...entry, job: { ...entry.job, stage: 'merging', percent: 100 } })
        later(TICK_MS, () => stepTranscribe(id, merged + 1))
      } else {
        finish(id, 'transcript_ready')
      }
      return
    }
    const percent = Math.min(100, open.percent + STEP_PERCENT)
    const moved: TrackInfo = percent >= 100 ? { ...open, state: 'done', percent: 100, words: WORDS[open.track] } : { ...open, state: 'running', percent }
    const tracks = entry.meeting.tracks.map((t) => (t.track === open.track ? moved : t))
    publish(id, { meeting: { ...entry.meeting, tracks }, job: { ...entry.job, stage: 'transcribing', percent: progressOf(tracks), tracks: tracks.map(jobTrack) } })
    later(TICK_MS, () => stepTranscribe(id))
  }

  function open(id: string, known?: KnownMeeting): Entry {
    const entry = build(kindFor(scenario, known), id, now, known)
    entries.set(id, entry)
    if (entry.job) jobs.set(entry.job.id, entry.job)
    if (RUNS_TO_THE_END.has(scenario) && entry.job) {
      if (entry.job.kind === 'summary') later(SUMMARY_MS, () => finish(id, 'done'))
      else later(TICK_MS, () => stepTranscribe(id))
    }
    return entry
  }

  return {
    async getMeeting(id) {
      // A backend that isn't running looks like a failed network call, not an error body.
      if (scenario === 'processing-offline') throw new TypeError('Failed to fetch')
      const cached = entries.get(id)
      if (cached) return cached.meeting
      let pending = opening.get(id)
      if (!pending) {
        pending = (async () => open(id, scenario === 'auto' ? await source?.find(id) : undefined))()
        opening.set(id, pending)
      }
      return (await pending).meeting
    },

    async getJob(id) {
      const job = jobs.get(id)
      if (!job) throw apiError(404, 'NOT_FOUND', "Tala can't find that job.")
      return job
    },

    async transcribe(id: string, request: TranscribeRequest = {}) {
      const entry = entries.get(id)
      if (!entry) throw apiError(404, 'NOT_FOUND', "Tala can't find that meeting.")
      const { status } = entry.meeting
      if (status === 'transcribing' || status === 'writing_summary' || status === 'recording' || status === 'stopping') {
        throw apiError(409, 'MEETING_BUSY', 'Tala is still working on this meeting. Wait for it to finish.', { status })
      }
      if (status !== 'transcription_failed' || entry.meeting.tracks.length === 0) {
        throw apiError(409, 'INVALID_STATE', 'This meeting has no audio to transcribe.', { status })
      }
      // Contract section 4: without a model, a track that already has words is kept; with one, every track runs again.
      const keep = (t: TrackInfo): boolean => !request.whisper_model && t.state === 'done' && (t.words ?? 0) > 0
      const tracks = entry.meeting.tracks.map((t) => (keep(t) ? t : { ...t, state: 'pending' as const, percent: 0, words: null }))
      const next = withJob({ ...entry.meeting, status: 'transcribing', error: null, tracks }, 'transcribe')
      if (next.job) next.job = { ...next.job, whisper_model: request.whisper_model ?? 'small' }
      publish(id, next)
      emit({ type: 'meeting.updated', data: { meeting_id: id, status: 'transcribing' } })
      later(TICK_MS, () => stepTranscribe(id))
      return { job_id: next.job?.id ?? '' }
    },

    async deleteMeeting(id) {
      const entry = entries.get(id)
      if (entry && (entry.meeting.status === 'transcribing' || entry.meeting.status === 'writing_summary')) {
        throw apiError(409, 'MEETING_BUSY', 'Tala is still working on this meeting. Wait for it to finish.', { status: entry.meeting.status })
      }
      entries.delete(id)
      await source?.remove(id)
      emit({ type: 'meeting.deleted', data: { meeting_id: id } })
    },

    startSummary(id) {
      const entry = entries.get(id)
      if (!entry) throw apiError(404, 'NOT_FOUND', "Tala can't find that meeting.")
      const next = withJob({ ...entry.meeting, status: 'writing_summary', error: null }, 'summary')
      publish(id, next)
      emit({ type: 'meeting.updated', data: { meeting_id: id, status: 'writing_summary' } })
      later(SUMMARY_MS, () => finish(id, 'done'))
    },

    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },

    dispose() {
      timers.forEach(clearTimeout)
      timers.clear()
      listeners.clear()
    }
  }
}
