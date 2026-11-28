import { ApiError, type CurrentRecording, type Devices, type RecordingMeeting, type TalaApi, type TalaEvent } from '@api'

export const OK_DEVICES: Devices = {
  microphone: { state: 'ok', name: 'Microphone Array (Realtek)' },
  computer_audio: { state: 'ok', name: 'Speakers (Realtek)' }
}

export const MEETING: RecordingMeeting = {
  id: 'mtg_00000000000000000000000000000001',
  title: 'Budget check-in',
  attendees: 'Maria Santos, Ken Ito',
  notes: 'Q4 spend',
  started_at: '2026-11-28T15:30:00Z',
  consent_confirmed_at: '2026-11-28T15:29:00Z'
}

export const apiError = (status: number, code: string, message: string, details: Record<string, unknown> = {}): ApiError =>
  new ApiError(status, { code, message, details })

export type StubApi = { [K in keyof TalaApi]: ReturnType<typeof vi.fn<TalaApi[K]>> } & {
  /** Plays an event to every listener, by hand: no sockets, no timers. */
  emit(event: TalaEvent): void
  listeners: number
}

/** A TalaApi where every call is a vi.fn that answers at once. Tests drive the events themselves. */
export function stubApi(over: Partial<{ devices: Devices; current: CurrentRecording | null }> = {}): StubApi {
  const listeners = new Set<(event: TalaEvent) => void>()
  const api = {
    getStatus: vi.fn<TalaApi['getStatus']>(async () => ({ api_key_set: true, whisper_model: 'small', whisper_model_ready: true, recording: false, soundcheck: false })),
    getDevices: vi.fn<TalaApi['getDevices']>(async () => over.devices ?? OK_DEVICES),
    startSoundcheck: vi.fn<TalaApi['startSoundcheck']>(async () => ({ devices: over.devices ?? OK_DEVICES, expires_at: '2026-11-28T15:31:00Z', timeout_s: 60 })),
    stopSoundcheck: vi.fn<TalaApi['stopSoundcheck']>(async () => undefined),
    startRecording: vi.fn<TalaApi['startRecording']>(async () => ({
      meeting_id: MEETING.id,
      started_at: new Date().toISOString(),
      consent_confirmed_at: new Date().toISOString(),
      tracks: ['me', 'others'],
      warnings: []
    })),
    getCurrentRecording: vi.fn<TalaApi['getCurrentRecording']>(async () => over.current ?? null),
    stopRecording: vi.fn<TalaApi['stopRecording']>(async () => ({ meeting_id: MEETING.id, duration_s: 10 })),
    getMeeting: vi.fn<TalaApi['getMeeting']>(async () => MEETING),
    patchMeeting: vi.fn<TalaApi['patchMeeting']>(async (_id, patch) => ({ ...MEETING, ...patch })),
    subscribe: vi.fn<TalaApi['subscribe']>((l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    })
  }
  const stub = Object.assign(api, { emit: (event: TalaEvent) => listeners.forEach((l) => l(event)) })
  Object.defineProperty(stub, 'listeners', { get: () => listeners.size })
  return stub as unknown as StubApi
}
