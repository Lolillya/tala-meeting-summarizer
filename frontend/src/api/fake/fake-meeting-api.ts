import type { MeetingApi } from '../meeting-api'
import type { MeetingScenario } from '../meeting-scenarios'
import type { AudioPlayback, ExportChoice, MeetingDetail, MeetingEditPatch, MeetingEvent, PlaybackState } from '../meeting-types'
import type { MeetingStatus } from '../meetings-types'
import { ApiError } from '../types'
import { countPeople } from '../attendees'
import { buildDetail, buildTranscript, folderName, type DetailKind, type MeetingBase } from './fake-meeting-data'

/** The meeting every Meeting and Processing scenario opens. */
export const SCENARIO_MEETING_ID = `mtg_${'0'.repeat(30)}99`
const SUMMARY_MS = 4000
const PLAY_TICK_MS = 250
/** Where the design's player sits: 14:02. */
const DESIGN_POSITION_S = 14 * 60 + 2
const BUSY: ReadonlySet<MeetingStatus> = new Set(['recording', 'stopping', 'transcribing', 'writing_summary'])
const NAMES = ['Maria Santos', 'Ken Ito', 'Priya Nair', 'Tomás Ruiz', 'Aisha Bello', 'Leo Park', 'Jonas Berg', 'Dana Cruz', 'Sam Okoye', 'Rin Sato', 'Eli Moreau', 'Ana Reyes']
const EXT: Record<ExportChoice, string> = { md: 'md', docx: 'docx', txt: 'txt', pdf: 'pdf' }

/** What a fake knows about a meeting that another fake (the list, or Processing) owns. */
export interface DirectoryEntry {
  title: string
  started_at: string
  duration_s: number
  /** Names, when the other fake has them. Otherwise the first `attendee_count` of a fixed list. */
  attendees?: string
  attendee_count: number
  status: MeetingStatus
}

/** Lets the Meeting fake follow the other fakes. `requestSummary` is how Generate summary reaches whoever owns the status. */
export interface MeetingDirectory {
  find(id: string): Promise<DirectoryEntry | undefined>
  requestSummary(id: string): Promise<void>
  update(id: string, patch: { title?: string; attendee_count?: number }): Promise<void>
  remove(id: string): Promise<void>
}

export type FakeMeetingApi = MeetingApi & {
  /** The meeting a scenario opened, in the state it is in now, so Processing can follow it. */
  known(id: string): DirectoryEntry | undefined
  dispose: () => void
}

const apiError = (status: number, code: string, message: string, details: Record<string, unknown> = {}): ApiError =>
  new ApiError(status, { code, message, details })
const local = (y: number, mo: number, d: number, h: number, mi: number): string => new Date(y, mo - 1, d, h, mi).toISOString()

/** The design's meetings. Budget check-in is today, 15:30; the others are the dates on the design frames. */
function scenarioMeeting(scenario: MeetingScenario, id: string, now: Date): { kind: DetailKind; base: MeetingBase } {
  const weekly: MeetingBase = {
    id,
    title: 'Weekly product sync',
    started_at: local(2026, 11, 24, 10, 0),
    duration_s: 2530,
    attendees: 'Maria Santos, Ken Ito, Priya Nair, Tomás Ruiz, Aisha Bello, Leo Park',
    notes: 'Release scope for 2.4\nConsent wording\nExport and the import bug',
    status: 'done',
    audio_bytes: 84_512_345,
    summary_written_at: local(2026, 11, 24, 10, 44)
  }
  switch (scenario) {
    case 'meeting-transcript-ready': {
      const start = new Date(now)
      start.setHours(15, 30, 0, 0)
      return {
        kind: 'ready',
        base: { ...weekly, title: 'Budget check-in', started_at: start.toISOString(), duration_s: 22 * 60, attendees: 'Maria Santos, Ken Ito, Leo Park', notes: 'Q4 spend', status: 'transcript_ready', audio_bytes: undefined, transcript_bytes: 28_672 }
      }
    }
    case 'meeting-summary-failed':
      return {
        kind: 'failed',
        base: {
          ...weekly,
          title: 'Vendor call: Kestrel Audio',
          started_at: local(2026, 11, 26, 16, 0),
          duration_s: 35 * 60,
          attendees: 'Maria Santos, Jonas Berg (Kestrel Audio), Ken Ito',
          notes: '',
          audio_bytes: 70_464_307,
          transcript_bytes: 34_816,
          failed_at: local(2026, 11, 26, 16, 41)
        }
      }
    case 'meeting-regenerate-failed':
      return { kind: 'regen_failed', base: { ...weekly, failed_at: local(2026, 11, 24, 16, 5) } }
    default:
      return { kind: 'done', base: weekly }
  }
}

function fromDirectory(id: string, entry: DirectoryEntry): { kind: DetailKind; base: MeetingBase } {
  const kind: DetailKind = entry.status === 'done' ? 'done' : entry.status === 'summary_failed' ? 'failed' : 'ready'
  const attendees = entry.attendees ?? NAMES.slice(0, entry.attendee_count).join(', ')
  return { kind, base: { id, title: entry.title, started_at: entry.started_at, duration_s: entry.duration_s, attendees, notes: '', status: entry.status } }
}

/** A player with no audio: a clock that moves while "playing". Phase 5 replaces it with `<audio>`. */
export function createFakePlayback(durationS: number, startS = 0): AudioPlayback & { state: PlaybackState } {
  const listeners = new Set<(state: PlaybackState) => void>()
  let state: PlaybackState = { position_s: Math.min(startS, durationS), playing: false, rate: 1 }
  let timer: ReturnType<typeof setInterval> | null = null
  const set = (next: Partial<PlaybackState>): void => {
    state = { ...state, ...next }
    listeners.forEach((l) => l(state))
  }
  const stop = (): void => {
    if (timer) clearInterval(timer)
    timer = null
  }
  return {
    duration_s: durationS,
    get state() {
      return state
    },
    getState: () => state,
    play() {
      if (state.playing) return
      // Playing from the end starts again from the start, like a media player.
      if (state.position_s >= durationS) set({ position_s: 0 })
      set({ playing: true })
      timer = setInterval(() => {
        const position = Math.min(durationS, state.position_s + (PLAY_TICK_MS / 1000) * state.rate)
        if (position >= durationS) {
          stop()
          set({ position_s: durationS, playing: false })
        } else set({ position_s: position })
      }, PLAY_TICK_MS)
    },
    release() {
      // No file to let go of: the clock just stops.
      this.pause()
    },
    pause() {
      stop()
      if (state.playing) set({ playing: false })
    },
    seek: (seconds) => set({ position_s: Math.min(durationS, Math.max(0, seconds)) }),
    setRate: (rate) => set({ rate }),
    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    dispose() {
      stop()
      listeners.clear()
      state = { ...state, playing: false }
    }
  }
}

/**
 * An in-memory MeetingApi that follows docs/api-contract.md. `scenario` fixes one meeting in the state of a design
 * frame. `auto` follows the other fakes through `directory`: it shows whichever meeting was opened, in the status
 * the list or Processing say it has.
 * Writing a summary takes a few seconds and then ends in Done. Nothing here writes one unless `requestSummary` is called.
 */
export function createFakeMeetingApi(scenario: MeetingScenario | 'auto', directory?: MeetingDirectory, now: Date = new Date()): FakeMeetingApi {
  // A scenario fixes the one scenario meeting. Every other meeting follows the directory, like `auto`.
  const owns = (id: string): boolean => scenario !== 'auto' && id === SCENARIO_MEETING_ID
  // The state of the meeting a scenario fixes. In `auto` the status always comes from the directory.
  let own: { kind: DetailKind; detail: MeetingDetail } | null = null
  // Edits made in `auto`, kept so a refetch shows them.
  const edits = new Map<string, MeetingEditPatch>()
  const deleted = new Set<string>()
  const listeners = new Set<(event: MeetingEvent) => void>()
  const timers = new Set<ReturnType<typeof setTimeout>>()
  const playbacks = new Set<AudioPlayback>()

  const emit = (event: MeetingEvent): void => listeners.forEach((l) => l(event))
  const later = (ms: number, fn: () => void): void => {
    const t = setTimeout(() => {
      timers.delete(t)
      fn()
    }, ms)
    timers.add(t)
  }

  const withEdits = (detail: MeetingDetail): MeetingDetail => {
    const edit = edits.get(detail.id)
    if (!edit) return detail
    const attendees = edit.attendees ?? detail.attendees
    return { ...detail, ...edit, attendees, attendee_count: countPeople(attendees) }
  }

  async function load(id: string): Promise<MeetingDetail> {
    if (scenario === 'meeting-offline') throw new TypeError('Failed to fetch')
    if (deleted.has(id)) throw apiError(404, 'NOT_FOUND', "Tala can't find that meeting.")
    if (owns(id)) {
      if (!own) {
        const { kind, base } = scenarioMeeting(scenario as MeetingScenario, id, now)
        own = { kind, detail: buildDetail(kind, base) }
      }
      return own.detail
    }
    const entry = await directory?.find(id)
    if (!entry) throw apiError(404, 'NOT_FOUND', "Tala can't find that meeting.")
    const { kind, base } = fromDirectory(id, entry)
    return withEdits(buildDetail(kind, base))
  }

  const need = (detail: MeetingDetail, what: 'summary' | 'transcript'): void => {
    const hasTranscript = !['recording', 'stopping', 'transcribing', 'transcription_failed'].includes(detail.status)
    if ((what === 'summary' && !detail.has_summary) || (what === 'transcript' && !hasTranscript)) {
      throw apiError(409, 'INVALID_STATE', what === 'summary' ? 'This meeting has no summary yet.' : 'This meeting has no transcript yet.', { status: detail.status })
    }
  }

  return {
    async getMeeting(id) {
      return load(id)
    },

    async getTranscript(id) {
      const detail = await load(id)
      need(detail, 'transcript')
      return { segments: buildTranscript(detail.duration_s), whisper_model: 'small' }
    },

    async patchMeeting(id, patch) {
      const detail = await load(id)
      if (scenario === 'meeting-edit-fails' && owns(id)) throw apiError(500, 'INTERNAL_ERROR', "Tala couldn't save these changes. Try again in a moment.")
      // Contract section 4: limits, and an empty title becomes "Meeting".
      const fields: Record<string, string> = {}
      if (patch.title !== undefined && patch.title.length > 200) fields['title'] = 'Use 200 characters or fewer.'
      if (patch.attendees !== undefined && patch.attendees.length > 2000) fields['attendees'] = 'Use 2,000 characters or fewer.'
      if (patch.notes !== undefined && patch.notes.length > 20000) fields['notes'] = 'Use 20,000 characters or fewer.'
      if (Object.keys(fields).length > 0) throw apiError(422, 'VALIDATION_ERROR', 'Some details are too long.', { fields })
      const clean: MeetingEditPatch = { ...patch, ...(patch.title !== undefined ? { title: patch.title.trim() || 'Meeting' } : {}) }
      const attendees = clean.attendees ?? detail.attendees
      if (owns(id) && own) {
        own = { ...own, detail: { ...own.detail, ...clean, attendees, attendee_count: countPeople(attendees) } }
        return own.detail
      }
      edits.set(id, { ...edits.get(id), ...clean })
      await directory?.update(id, { title: clean.title, attendee_count: clean.attendees === undefined ? undefined : countPeople(attendees) })
      return withEdits(detail)
    },

    async deleteMeeting(id) {
      const detail = await load(id)
      if (BUSY.has(detail.status)) throw apiError(409, 'MEETING_BUSY', 'Tala is still working on this meeting. Wait for it to finish.', { status: detail.status })
      deleted.add(id)
      await directory?.remove(id)
      emit({ type: 'meeting.deleted', data: { meeting_id: id } })
    },

    async requestSummary(id) {
      const detail = await load(id)
      // Contract section 4 (Summary), in this order: NOT_FOUND, MEETING_BUSY, INVALID_STATE, API_KEY_MISSING.
      if (BUSY.has(detail.status)) throw apiError(409, 'MEETING_BUSY', 'Tala is still working on this meeting. Wait for it to finish.', { status: detail.status })
      if (!['transcript_ready', 'summary_failed', 'done'].includes(detail.status)) {
        throw apiError(409, 'INVALID_STATE', 'This meeting has no transcript yet.', { status: detail.status })
      }
      if (scenario === 'meeting-needs-api-key' && owns(id)) {
        throw apiError(409, 'API_KEY_MISSING', 'Tala needs your Claude API key to write a summary. Set it in Settings, then try again.')
      }
      const job_id = `job_${'0'.repeat(31)}3`
      if (!owns(id)) {
        await directory?.requestSummary(id)
        return { job_id }
      }
      if (own) own = { ...own, detail: { ...own.detail, status: 'writing_summary', error: null } }
      emit({ type: 'meeting.updated', data: { meeting_id: id, status: 'writing_summary' } })
      later(SUMMARY_MS, () => {
        if (!own) return
        const done = buildDetail('done', { ...scenarioMeeting(scenario as MeetingScenario, id, now).base, title: own.detail.title, attendees: own.detail.attendees, notes: own.detail.notes, summary_written_at: new Date().toISOString() })
        own = { kind: 'done', detail: done }
        emit({ type: 'job.done', data: { job_id, kind: 'summary', meeting_id: id, status: 'done' } })
        emit({ type: 'meeting.updated', data: { meeting_id: id, status: 'done' } })
      })
      return { job_id }
    },

    async exportMeeting(id, choice) {
      const detail = await load(id)
      // Contract section 4 (Export): md and docx need a summary, txt needs a transcript. PDF is made from the summary.
      if (choice !== 'txt') need(detail, 'summary')
      else need(detail, 'transcript')
      return { file_name: `${folderName(detail.started_at, detail.title)}.${EXT[choice]}` }
    },

    async saveExportToFolder(id) {
      const detail = await load(id)
      need(detail, 'summary')
      return { folder_path: detail.folder_path, files: [{ name: 'summary.docx', size_bytes: 18_432 }, { name: 'summary.txt', size_bytes: 5_120 }] }
    },

    async openFolder() {
      // The real call is Electron's shell.openPath. Nothing to open here.
    },

    async getSettings() {
      return { your_name: 'Maria Santos', claude_model: 'claude-sonnet-5-5', claude_model_label: 'Claude Sonnet 5.5' }
    },

    openPlayback(id, durationS) {
      const playback = createFakePlayback(durationS, owns(id) ? DESIGN_POSITION_S : 0)
      playbacks.add(playback)
      const dispose = playback.dispose.bind(playback)
      playback.dispose = () => {
        playbacks.delete(playback)
        dispose()
      }
      return playback
    },

    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },

    known(id) {
      if (!own || own.detail.id !== id) return undefined
      const { title, started_at, duration_s, attendees, attendee_count, status } = own.detail
      return { title, started_at, duration_s, attendees, attendee_count, status }
    },

    dispose() {
      timers.forEach(clearTimeout)
      timers.clear()
      listeners.clear()
      playbacks.forEach((p) => p.dispose())
      playbacks.clear()
    }
  }
}
