import type { TalaApi } from '../tala-api'
import type { Scenario } from '../scenarios'
import {
  ApiError,
  type ApiWarning,
  type CurrentRecording,
  type Devices,
  type MeetingPatch,
  type RecordingMeeting,
  type RecordingStarted,
  type RecordingStopped,
  type SoundcheckInfo,
  type StartRecordingRequest,
  type Status,
  type TalaEvent,
  type Track
} from '../types'

const TICK_MS = 100
const SOUNDCHECK_TIMEOUT_S = 60
const STOPPING_MS = 2000
const MIC_SILENT_AFTER_MS = 2000
const GB = 1024 ** 3
const SEED_ELAPSED_S = 872
const SEED_MEETING_ID = `mtg_${'0'.repeat(31)}1`

const MIC_NAME = 'Microphone Array (Realtek)'
const SPEAKERS_NAME = 'Speakers (Realtek)'

const MESSAGES = {
  MICROPHONE_BLOCKED: 'Windows is blocking your microphone. Turn on microphone access for desktop apps, then try again.',
  NO_AUDIO_DEVICE: "Tala can't find a microphone or computer audio. Plug in a headset or turn on your speakers, then try again.",
  CONSENT_REQUIRED: 'Confirm that everyone in the meeting has been told it is being recorded.',
  ALREADY_RECORDING: 'Tala is already recording.',
  NOT_RECORDING: 'Nothing is being recorded.',
  NOT_FOUND: "Tala can't find that meeting."
} as const

const WARNINGS = {
  NO_COMPUTER_AUDIO: { code: 'NO_COMPUTER_AUDIO', message: "Tala can't hear your computer audio. Others won't appear in the transcript." },
  NO_MICROPHONE: { code: 'NO_MICROPHONE', message: "Tala can't find a microphone. Me won't appear in the transcript." },
  MIC_SILENT: { code: 'MIC_SILENT', message: 'Your mic is silent.' }
} satisfies Record<string, ApiWarning>

const fail = (status: number, code: keyof typeof MESSAGES): ApiError =>
  new ApiError(status, { code, message: MESSAGES[code], details: {} })

/** A made-up but steady speech pattern: bursts of talking and gaps, per track. */
function level(seconds: number, seed: number): number {
  const talking = Math.sin(seconds / 2.3 + seed) + Math.sin(seconds / 5.1 + seed * 2) > 0.2
  return talking ? 0.3 + 0.35 * Math.abs(Math.sin(seconds * 3.1 + seed)) : 0.02
}

function devicesFor(scenario: Scenario): Devices {
  const micMissing = scenario === 'mic-blocked' || scenario === 'no-microphone'
  return {
    microphone: {
      state: scenario === 'mic-blocked' ? 'blocked' : scenario === 'no-microphone' ? 'not_found' : 'ok',
      name: micMissing ? null : MIC_NAME
    },
    computer_audio: {
      state: scenario === 'no-computer-audio' ? 'not_found' : 'ok',
      name: scenario === 'no-computer-audio' ? null : SPEAKERS_NAME
    }
  }
}

export type FakeTalaApi = TalaApi & { dispose: () => void }

/**
 * An in-memory TalaApi that follows docs/api-contract.md and plays events on timers: levels, the
 * stopping step and the mic-silent warning. `scenario` picks the state it starts in.
 * Consent is enforced here too: start fails with CONSENT_REQUIRED unless `consent_confirmed` is true.
 */
export function createFakeApi(scenario: Scenario): FakeTalaApi {
  const listeners = new Set<(event: TalaEvent) => void>()
  const meetings = new Map<string, RecordingMeeting>()
  const devices = devicesFor(scenario)

  let current: CurrentRecording | null = null
  let soundcheckUntil = 0
  let levelsSource: 'recording' | 'soundcheck' | null = null
  let levelsTimer: ReturnType<typeof setInterval> | undefined
  let levelsStart = Date.now()
  let stopTimer: ReturnType<typeof setTimeout> | undefined
  let silentTimer: ReturnType<typeof setTimeout> | undefined

  const emit = (event: TalaEvent): void => listeners.forEach((l) => l(event))

  function stopLevels(): void {
    clearInterval(levelsTimer)
    levelsTimer = undefined
    levelsSource = null
  }

  function startLevels(source: 'recording' | 'soundcheck'): void {
    stopLevels()
    levelsSource = source
    levelsStart = Date.now()
    levelsTimer = setInterval(() => {
      const t = (Date.now() - levelsStart) / 1000
      if (source === 'soundcheck' && Date.now() > soundcheckUntil) {
        stopLevels()
        emit({ type: 'soundcheck.stopped', data: { reason: 'timeout' } })
        return
      }
      const tracks = current?.tracks ?? []
      const micOpen = source === 'recording' ? tracks.includes('me') : devices.microphone.state === 'ok'
      const othersOpen = source === 'recording' ? tracks.includes('others') : devices.computer_audio.state === 'ok'
      const micSilent = current?.warnings.some((w) => w.code === 'MIC_SILENT') ?? false
      // The computer audio is quiet for the first seconds of a sound check ("No sound yet").
      const others = source === 'soundcheck' ? (t < 6 ? 0 : level(t - 6, 4)) : level(t, 4)
      emit({
        type: 'audio.levels',
        data: { source, me: micOpen ? (micSilent ? 0 : level(t, 1)) : null, others: othersOpen ? others : null }
      })
    }, TICK_MS)
  }

  function addWarning(warning: ApiWarning): void {
    if (!current) return
    current = { ...current, warnings: [...current.warnings, warning] }
    emit({ type: 'recording.warning', data: { meeting_id: current.meeting_id, warning } })
  }

  function beginStopping(): number {
    if (!current) throw fail(409, 'NOT_RECORDING')
    // A second Stop while stopping changes nothing: no second event, no second timer.
    if (current.state === 'stopping') return current.elapsed_s
    const id = current.meeting_id
    const durationS = Math.round((Date.now() - Date.parse(current.started_at)) / 1000)
    current = { ...current, state: 'stopping', elapsed_s: durationS }
    clearTimeout(silentTimer)
    stopLevels()
    emit({ type: 'recording.stopping', data: { meeting_id: id, reason: 'user' } })
    // The "stopping" scenario stays on this step so QA can look at it.
    if (scenario !== 'stopping') {
      stopTimer = setTimeout(() => {
        current = null
        emit({ type: 'recording.stopped', data: { meeting_id: id, duration_s: durationS, reason: 'user', job_id: `job_${'0'.repeat(31)}1` } })
      }, STOPPING_MS)
    }
    return durationS
  }

  if (scenario === 'recording' || scenario === 'recording-960x600' || scenario === 'mic-silent' || scenario === 'stopping') {
    const startedAt = new Date(Date.now() - SEED_ELAPSED_S * 1000).toISOString()
    meetings.set(SEED_MEETING_ID, {
      id: SEED_MEETING_ID,
      title: 'Budget check-in',
      attendees: 'Maria Santos, Ken Ito, Leo Park',
      notes: 'Q4 spend so far\nTravel budget for January: hold at £8,000\nTools renewal: Figma and Zoom',
      started_at: startedAt,
      consent_confirmed_at: new Date(Date.parse(startedAt) - 60_000).toISOString()
    })
    current = {
      meeting_id: SEED_MEETING_ID,
      state: 'recording',
      started_at: startedAt,
      elapsed_s: SEED_ELAPSED_S,
      tracks: ['me', 'others'],
      warnings: scenario === 'mic-silent' ? [WARNINGS.MIC_SILENT] : []
    }
    if (scenario === 'stopping') beginStopping()
    else startLevels('recording')
  }

  return {
    async getStatus(): Promise<Status> {
      return { api_key_set: true, whisper_model: 'small', whisper_model_ready: true, recording: current !== null, soundcheck: levelsSource === 'soundcheck' }
    },

    async getDevices() {
      // A backend that isn't running looks like a failed network call, not an error body.
      if (scenario === 'offline') throw new TypeError('Failed to fetch')
      return devices
    },

    async startSoundcheck(): Promise<SoundcheckInfo> {
      if (scenario === 'offline') throw new TypeError('Failed to fetch')
      soundcheckUntil = Date.now() + SOUNDCHECK_TIMEOUT_S * 1000
      if (!current && levelsSource !== 'soundcheck') startLevels('soundcheck')
      return { devices, expires_at: new Date(soundcheckUntil).toISOString(), timeout_s: SOUNDCHECK_TIMEOUT_S }
    },

    async stopSoundcheck() {
      if (levelsSource !== 'soundcheck') return
      stopLevels()
      emit({ type: 'soundcheck.stopped', data: { reason: 'request' } })
    },

    async startRecording(request: StartRecordingRequest): Promise<RecordingStarted> {
      if (request.consent_confirmed !== true) throw fail(400, 'CONSENT_REQUIRED')
      if (current) throw fail(409, 'ALREADY_RECORDING')
      if (devices.microphone.state === 'blocked') throw fail(409, 'MICROPHONE_BLOCKED')
      if (devices.microphone.state !== 'ok' && devices.computer_audio.state !== 'ok') throw fail(409, 'NO_AUDIO_DEVICE')
      if (scenario === 'disk-full') {
        throw new ApiError(507, {
          code: 'DISK_FULL',
          message: 'This PC is almost out of space. Tala needs 2 GB free to start a recording.',
          details: { free_bytes: Math.round(1.2 * GB), required_bytes: 2 * GB }
        })
      }

      const tracks: Track[] = []
      const warnings: ApiWarning[] = []
      if (devices.microphone.state === 'ok') tracks.push('me')
      else warnings.push(WARNINGS.NO_MICROPHONE)
      if (devices.computer_audio.state === 'ok') tracks.push('others')
      else warnings.push(WARNINGS.NO_COMPUTER_AUDIO)

      const id = `mtg_${crypto.randomUUID().replaceAll('-', '')}`
      const startedAt = new Date().toISOString()
      meetings.set(id, {
        id,
        title: request.title.trim() || 'Meeting',
        attendees: request.attendees,
        notes: request.notes,
        started_at: startedAt,
        consent_confirmed_at: startedAt
      })
      if (levelsSource === 'soundcheck') emit({ type: 'soundcheck.stopped', data: { reason: 'recording_started' } })
      current = { meeting_id: id, state: 'recording', started_at: startedAt, elapsed_s: 0, tracks, warnings }
      startLevels('recording')
      emit({ type: 'recording.started', data: { meeting_id: id, started_at: startedAt, tracks, warnings } })
      if (scenario === 'mic-silent') silentTimer = setTimeout(() => addWarning(WARNINGS.MIC_SILENT), MIC_SILENT_AFTER_MS)
      return { meeting_id: id, started_at: startedAt, consent_confirmed_at: startedAt, tracks, warnings }
    },

    async getCurrentRecording() {
      if (!current) return null
      const elapsed = current.state === 'recording' ? Math.round((Date.now() - Date.parse(current.started_at)) / 1000) : current.elapsed_s
      return { ...current, elapsed_s: elapsed }
    },

    async stopRecording(): Promise<RecordingStopped> {
      const id = current?.meeting_id ?? ''
      return { meeting_id: id, duration_s: beginStopping() }
    },

    async getMeeting(id) {
      const meeting = meetings.get(id)
      if (!meeting) throw fail(404, 'NOT_FOUND')
      return meeting
    },

    async patchMeeting(id: string, patch: MeetingPatch) {
      const meeting = meetings.get(id)
      if (!meeting) throw fail(404, 'NOT_FOUND')
      const updated = { ...meeting, ...patch }
      meetings.set(id, updated)
      return updated
    },

    subscribe(listener) {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },

    dispose() {
      stopLevels()
      clearTimeout(stopTimer)
      clearTimeout(silentTimer)
      listeners.clear()
    }
  }
}
