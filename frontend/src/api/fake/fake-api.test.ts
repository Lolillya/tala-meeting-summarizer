import { ApiError } from '../types'
import { createFakeApi, type FakeTalaApi } from './fake-api'

const request = { title: 'Budget check-in', attendees: '', notes: '', consent_confirmed: true }
let api: FakeTalaApi

afterEach(() => api.dispose())

describe('fake API', () => {
  it('refuses to record without consent', async () => {
    api = createFakeApi('ready')
    await expect(api.startRecording({ ...request, consent_confirmed: false })).rejects.toMatchObject({ code: 'CONSENT_REQUIRED', status: 400 })
    expect(await api.getCurrentRecording()).toBeNull()
  })

  it('starts, reports the recording and stops it', async () => {
    api = createFakeApi('ready')
    const events: string[] = []
    api.subscribe((e) => events.push(e.type))
    const started = await api.startRecording(request)
    expect(started.tracks).toEqual(['me', 'others'])
    expect((await api.getCurrentRecording())?.state).toBe('recording')
    await expect(api.startRecording(request)).rejects.toMatchObject({ code: 'ALREADY_RECORDING' })
    await api.stopRecording()
    expect((await api.getCurrentRecording())?.state).toBe('stopping')
    expect(events).toEqual(expect.arrayContaining(['recording.started', 'recording.stopping']))
  })

  it.each([
    ['mic-blocked', 'MICROPHONE_BLOCKED', 409],
    ['disk-full', 'DISK_FULL', 507]
  ] as const)('refuses to start in the %s scenario', async (scenario, code, status) => {
    api = createFakeApi(scenario)
    const error = await api.startRecording(request).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code, status })
  })

  it('warns and records one track when computer audio is missing', async () => {
    api = createFakeApi('no-computer-audio')
    const started = await api.startRecording(request)
    expect(started.tracks).toEqual(['me'])
    expect(started.warnings.map((w) => w.code)).toEqual(['NO_COMPUTER_AUDIO'])
  })

  it('rejects like a failed network call when the backend is offline', async () => {
    api = createFakeApi('offline')
    await expect(api.getDevices()).rejects.toBeInstanceOf(TypeError)
  })
})
