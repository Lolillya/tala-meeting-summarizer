import type { TalaApi } from '../tala-api'
import type { CurrentRecording, Devices, MeetingPatch, RecordingMeeting, RecordingStarted, RecordingStopped, SoundcheckInfo, StartRecordingRequest, Status, TalaEvent } from '../types'
import { seg, type Http } from './client'
import type { EventStream } from './events'

const RECORD_EVENTS: ReadonlySet<string> = new Set(['audio.levels', 'soundcheck.stopped', 'recording.started', 'recording.warning', 'recording.stopping', 'recording.stopped'])

/** Picks only the fields the contract names, so nothing else is ever sent. */
export function pick<T extends object, K extends keyof T>(source: T, keys: readonly K[]): Pick<T, K> {
  const out: Partial<Pick<T, K>> = {}
  for (const k of keys) if (source[k] !== undefined) out[k] = source[k]
  return out as Pick<T, K>
}

export function createRecordApi(http: Http, stream: EventStream): TalaApi {
  return {
    getStatus: () => http.json<Status>('GET', '/status'),
    getDevices: () => http.json<Devices>('GET', '/devices'),
    startSoundcheck: () => http.json<SoundcheckInfo>('POST', '/soundcheck'),
    stopSoundcheck: () => http.json<void>('DELETE', '/soundcheck'),
    startRecording: (request: StartRecordingRequest) =>
      http.json<RecordingStarted>('POST', '/recordings', pick(request, ['title', 'attendees', 'notes', 'consent_confirmed'])),
    getCurrentRecording: () => http.json<CurrentRecording | null>('GET', '/recordings/current'),
    stopRecording: () => http.json<RecordingStopped>('POST', '/recordings/current/stop'),
    getMeeting: (id) => http.json<RecordingMeeting>('GET', `/meetings/${seg(id)}`),
    patchMeeting: (id, patch: MeetingPatch) => http.json<RecordingMeeting>('PATCH', `/meetings/${seg(id)}`, pick(patch, ['title', 'attendees', 'notes'])),
    subscribe: (listener) =>
      stream.subscribe((event) => {
        if (RECORD_EVENTS.has(event.type)) listener(event as TalaEvent)
      })
  }
}
