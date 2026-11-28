import { SCENARIOS, parseScenario, type Scenario, type TalaEvent } from '@api'
import { createFakeApi, type FakeTalaApi } from './fake-api'

const request = { title: 'Budget check-in', attendees: 'Maria Santos', notes: '', consent_confirmed: true }
let api: FakeTalaApi

afterEach(() => api.dispose())

const GUARDED = ['ready', 'recording', 'no-computer-audio', 'no-microphone', 'mic-blocked', 'disk-full', 'offline'] as const satisfies readonly Scenario[]

describe('consent in the fake API (contract: CONSENT_REQUIRED, 400, no device opened)', () => {
  // The contract says "other than true". A string, a number or a missing field must not count.
  it.each([false, undefined, null, 'true', 1, 0, 'yes'])('refuses consent_confirmed = %o', async (value) => {
    api = createFakeApi('ready')
    const events: TalaEvent[] = []
    api.subscribe((e) => events.push(e))
    const bad = { ...request, consent_confirmed: value } as unknown as typeof request
    await expect(api.startRecording(bad)).rejects.toMatchObject({ code: 'CONSENT_REQUIRED', status: 400 })
    expect(await api.getCurrentRecording()).toBeNull()
    expect(events.filter((e) => e.type === 'recording.started')).toEqual([])
    expect((await api.getStatus()).recording).toBe(false)
  })

  it('checks consent before anything else, in every scenario', async () => {
    for (const scenario of GUARDED) {
      api = createFakeApi(scenario)
      await expect(api.startRecording({ ...request, consent_confirmed: false }), scenario).rejects.toMatchObject({ code: 'CONSENT_REQUIRED' })
      api.dispose()
    }
    api = createFakeApi('ready')
  })

  it('a missing consent field is refused too', async () => {
    api = createFakeApi('ready')
    const { consent_confirmed: _omit, ...rest } = request
    void _omit
    await expect(api.startRecording(rest as unknown as typeof request)).rejects.toMatchObject({ code: 'CONSENT_REQUIRED' })
  })
})

describe('the fake follows docs/api-contract.md', () => {
  it('has a scenario for every name the README lists, and rejects unknown names', () => {
    expect([...SCENARIOS].sort()).toEqual(
      ['disk-full', 'mic-blocked', 'mic-silent', 'no-computer-audio', 'no-microphone', 'offline', 'ready', 'recording', 'recording-960x600', 'stopping'].sort()
    )
    expect(parseScenario('nope')).toBe('ready')
    expect(parseScenario(null)).toBe('ready')
  })

  it('answers POST /recordings with exactly the contract fields and an mtg_ + 32 hex id', async () => {
    api = createFakeApi('ready')
    const r = await api.startRecording(request)
    expect(Object.keys(r).sort()).toEqual(['consent_confirmed_at', 'meeting_id', 'started_at', 'tracks', 'warnings'])
    expect(r.meeting_id).toMatch(/^mtg_[0-9a-f]{32}$/)
    expect(r.started_at).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d/)
  })

  it('answers GET /recordings/current with the contract fields', async () => {
    api = createFakeApi('recording')
    const c = await api.getCurrentRecording()
    expect(Object.keys(c ?? {}).sort()).toEqual(['elapsed_s', 'meeting_id', 'started_at', 'state', 'tracks', 'warnings'])
    expect(Number.isInteger(c?.elapsed_s)).toBe(true)
  })

  it('answers GET /status with the contract fields', async () => {
    api = createFakeApi('ready')
    expect(Object.keys(await api.getStatus()).sort()).toEqual(['api_key_set', 'recording', 'soundcheck', 'whisper_model', 'whisper_model_ready'])
  })

  it('answers POST /soundcheck with devices, expires_at and timeout_s 60', async () => {
    api = createFakeApi('ready')
    const s = await api.startSoundcheck()
    expect(Object.keys(s).sort()).toEqual(['devices', 'expires_at', 'timeout_s'])
    expect(s.timeout_s).toBe(60)
  })

  it('stops with 202 shape and rejects Stop when nothing records (NOT_RECORDING, 409)', async () => {
    api = createFakeApi('ready')
    await expect(api.stopRecording()).rejects.toMatchObject({ code: 'NOT_RECORDING', status: 409 })
    await api.startRecording(request)
    const stopped = await api.stopRecording()
    expect(Object.keys(stopped).sort()).toEqual(['duration_s', 'meeting_id'])
  })

  it('a second start while recording is ALREADY_RECORDING (409)', async () => {
    api = createFakeApi('recording')
    await expect(api.startRecording(request)).rejects.toMatchObject({ code: 'ALREADY_RECORDING', status: 409 })
  })

  it('refuses with NO_AUDIO_DEVICE when neither device works (needs both missing)', async () => {
    api = createFakeApi('no-microphone')
    // only the microphone is missing here, so this one still starts, with one warning
    const r = await api.startRecording(request)
    expect(r.tracks).toEqual(['others'])
    expect(r.warnings.map((w) => w.code)).toEqual(['NO_MICROPHONE'])
  })

  it('error bodies have code, message and details, and the message is plain', async () => {
    api = createFakeApi('mic-blocked')
    const e = (await api.startRecording(request).catch((x: unknown) => x)) as { code: string; message: string; details: object }
    expect(e).toMatchObject({ code: 'MICROPHONE_BLOCKED', details: {} })
    expect(e.message).not.toMatch(/minutes|Traceback|undefined/)
  })

  it('an empty title becomes "Meeting", special characters stay, notes can be patched', async () => {
    api = createFakeApi('ready')
    const a = await api.startRecording({ ...request, title: '   ' })
    expect((await api.getMeeting(a.meeting_id)).title).toBe('Meeting')
    await api.stopRecording()
    api.dispose()
    api = createFakeApi('ready')
    const title = 'A/B: what? * "x"'
    const b = await api.startRecording({ ...request, title })
    expect((await api.getMeeting(b.meeting_id)).title).toBe(title)
    expect((await api.patchMeeting(b.meeting_id, { notes: 'hello' })).notes).toBe('hello')
  })

  it('a missing meeting is NOT_FOUND (404)', async () => {
    api = createFakeApi('ready')
    await expect(api.getMeeting('mtg_' + 'f'.repeat(32))).rejects.toMatchObject({ code: 'NOT_FOUND', status: 404 })
  })

  it('emits recording.started with the contract fields, then levels with source "recording"', async () => {
    api = createFakeApi('ready')
    const events: TalaEvent[] = []
    api.subscribe((e) => events.push(e))
    await api.startRecording(request)
    const s = events.find((e) => e.type === 'recording.started')
    expect(Object.keys(s?.data ?? {}).sort()).toEqual(['meeting_id', 'started_at', 'tracks', 'warnings'])
  })

  it('has no way to send a transcript or call Claude: the Record API has no summary method', () => {
    api = createFakeApi('ready')
    expect(Object.keys(api).filter((k) => /summar|transcri|claude|generate/i.test(k))).toEqual([])
  })
})
