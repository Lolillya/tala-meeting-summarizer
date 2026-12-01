import { ApiError } from '../types'
import type { Settings } from '../settings-types'
import { createHttp } from './client'
import { createHttpApis } from './index'
import { createMeetingApi, modelLabel } from './meeting'
import { createMeetingsApi, listPath } from './meetings'
import { createProcessingApi } from './processing'
import { createRecordApi } from './record'
import { createSettingsApi } from './settings'
import type { EventStream } from './events'

const CONN = { baseUrl: 'http://127.0.0.1:5555', token: 'secret-token' }
const MEETING_ID = 'mtg_00000000000000000000000000000001'

interface Call {
  url: string
  init: RequestInit
}
const json = (body: unknown, status = 200): Response => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

/** A fetch that answers each call from `answer` and keeps the calls. */
function fakeFetch(answer: (call: Call) => Response | Promise<Response>): { fetchFn: typeof fetch; calls: Call[] } {
  const calls: Call[] = []
  const fetchFn = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const call = { url: String(input), init }
    calls.push(call)
    return answer(call)
  }) as typeof fetch
  return { fetchFn, calls }
}

const noStream: EventStream = { subscribe: () => () => undefined, onReconnect: () => () => undefined, emit: () => undefined, close: () => undefined }
const headerOf = (c: Call, name: string): string | undefined => (c.init.headers as Record<string, string> | undefined)?.[name]

describe('HTTP client', () => {
  it('sends the Bearer token on every call, and never puts it in the URL', async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}))
    const record = createRecordApi(createHttp(CONN, fetchFn), noStream)
    await record.getStatus()
    await record.getDevices()
    await record.getCurrentRecording()
    await record.stopSoundcheck()
    expect(calls).toHaveLength(4)
    for (const c of calls) {
      expect(headerOf(c, 'Authorization')).toBe('Bearer secret-token')
      expect(c.url).not.toContain('token=')
      expect(c.url.startsWith('http://127.0.0.1:5555/api/v1/')).toBe(true)
    }
  })

  it('uses ?token= only on the audio URL', () => {
    const http = createHttp(CONN, fakeFetch(() => json({})).fetchFn)
    expect(http.audioUrl(MEETING_ID, 'me')).toBe(`http://127.0.0.1:5555/api/v1/meetings/${MEETING_ID}/audio/me?token=secret-token`)
  })

  it('turns an error body into ApiError with code, message and details', async () => {
    const body = { error: { code: 'VALIDATION_ERROR', message: 'One field needs a change.', details: { fields: { output_folder: "Tala can't save to this folder." } } } }
    const settings = createSettingsApi(createHttp(CONN, fakeFetch(() => json(body, 422)).fetchFn), noStream)
    const error = await settings.patchSettings({ output_folder: 'x' }).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 422, code: 'VALIDATION_ERROR', message: 'One field needs a change.', details: { fields: { output_folder: "Tala can't save to this folder." } } })
  })

  it('maps a plain-text refusal to a generic ApiError', async () => {
    const http = createHttp(CONN, fakeFetch(() => new Response('Invalid host header', { status: 400 })).fetchFn)
    expect(await http.json('GET', '/status').catch((e: unknown) => e)).toMatchObject({ status: 400, code: 'BAD_REQUEST' })
    const down = createHttp(CONN, fakeFetch(() => new Response('oops', { status: 503 })).fetchFn)
    expect(await down.json('GET', '/status').catch((e: unknown) => e)).toMatchObject({ status: 503, code: 'INTERNAL_ERROR' })
  })

  it('turns a network failure into a plain Error, not an ApiError', async () => {
    const http = createHttp(CONN, (async () => {
      throw new TypeError('Failed to fetch')
    }) as typeof fetch)
    const error = await http.json('GET', '/status').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(Error)
    expect(error).not.toBeInstanceOf(ApiError)
  })

  it('resolves a 204 to undefined and a 200 null to null', async () => {
    const { fetchFn } = fakeFetch((c) => (c.init.method === 'DELETE' ? new Response(null, { status: 204 }) : json(null)))
    const record = createRecordApi(createHttp(CONN, fetchFn), noStream)
    await expect(record.stopSoundcheck()).resolves.toBeUndefined()
    await expect(record.getCurrentRecording()).resolves.toBeNull()
  })
})

describe('Request bodies carry only the contract fields', () => {
  it('Start recording sends the four fields', async () => {
    const { fetchFn, calls } = fakeFetch(() => json({ meeting_id: MEETING_ID }, 201))
    const record = createRecordApi(createHttp(CONN, fetchFn), noStream)
    const extra = { title: 'T', attendees: 'A', notes: 'N', consent_confirmed: true, token: 'x', extra: 1 }
    await record.startRecording(extra)
    expect(calls[0].init.method).toBe('POST')
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ title: 'T', attendees: 'A', notes: 'N', consent_confirmed: true })
  })

  it('Settings PATCH copies only the writable fields, and keeps language null', async () => {
    const { fetchFn, calls } = fakeFetch(() => json({}))
    const settings = createSettingsApi(createHttp(CONN, fetchFn), noStream)
    await settings.patchSettings({ language: null, your_name: 'Ana', api_key_set: true, secret: 'x' } as never)
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ language: null, your_name: 'Ana' })
  })

  it('Settings reply with a stray field yields exactly six keys', async () => {
    const reply = { your_name: 'Ana', whisper_model: 'small', language: null, claude_model: 'claude-sonnet-5-5', output_folder: 'C:\\Meetings', api_key_set: true, api_key: 'sk-leak', extra: 1 }
    const settings = createSettingsApi(createHttp(CONN, fakeFetch(() => json(reply)).fetchFn), noStream)
    const got: Settings = await settings.getSettings()
    expect(Object.keys(got).sort()).toEqual(['api_key_set', 'claude_model', 'language', 'output_folder', 'whisper_model', 'your_name'])
  })

  it('Meeting edit and Transcribe send only their fields; the summary body is {}', async () => {
    const { fetchFn, calls } = fakeFetch(() => json({ job_id: 'job_1' }, 202))
    const http = createHttp(CONN, fetchFn)
    await createMeetingApi(http, noStream).patchMeeting(MEETING_ID, { title: 'T', notes: 'N', extra: 1 } as never)
    await createProcessingApi(http, noStream).transcribe(MEETING_ID, { whisper_model: 'base' })
    await createProcessingApi(http, noStream).transcribe(MEETING_ID)
    await createMeetingsApi(http, noStream).requestSummary(MEETING_ID)
    expect(calls.map((c) => JSON.parse(String(c.init.body)))).toEqual([{ title: 'T', notes: 'N' }, { whisper_model: 'base' }, {}, {}])
  })

  it('lists with q and status only when they are set', () => {
    expect(listPath()).toBe('/meetings')
    expect(listPath({ q: 'budget plan', status: 'transcript_ready' })).toBe('/meetings?q=budget+plan&status=transcript_ready')
  })
})

describe('Summary is only written on request', () => {
  it('no client call writes a summary while the app reads', async () => {
    const { fetchFn, calls } = fakeFetch((c) => json(c.url.includes('/meetings?') ? { items: [] } : {}))
    const apis = createHttpApis(CONN, fetchFn)
    try {
      await apis.meetings.listMeetings()
      await apis.meeting.getMeeting(MEETING_ID)
      await apis.processing.getMeeting(MEETING_ID)
      expect(calls.some((c) => c.url.endsWith('/summary'))).toBe(false)
    } finally {
      apis.dispose()
    }
  })
})

describe('Model label', () => {
  const options = { whisper_models: [], languages: [], claude_models: [{ id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5' }] }

  it('comes from the options entry for the chosen model, never the raw id', async () => {
    expect(modelLabel(options, 'claude-sonnet-5-5')).toBe('Claude Sonnet 5.5')
    expect(modelLabel(options, 'claude-unknown')).toBe('Claude')
    const { fetchFn } = fakeFetch((c) => json(c.url.endsWith('/settings/options') ? options : { your_name: 'Ana', claude_model: 'claude-sonnet-5-5' }))
    const got = await createMeetingApi(createHttp(CONN, fetchFn), noStream).getSettings()
    expect(got).toEqual({ your_name: 'Ana', claude_model: 'claude-sonnet-5-5', claude_model_label: 'Claude Sonnet 5.5' })
  })
})
