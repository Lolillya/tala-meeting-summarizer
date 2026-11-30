import type { Job, ProcessingEvent } from '../processing-types'
import { createFakeProcessingApi, type FakeProcessingApi, type MeetingSource } from './fake-processing-api'

const NOW = new Date(2026, 10, 28, 18, 0)
let api: FakeProcessingApi

beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'], now: NOW }))
afterEach(() => {
  api.dispose()
  vi.useRealTimers()
})

function record(a: FakeProcessingApi): ProcessingEvent[] {
  const events: ProcessingEvent[] = []
  a.subscribe((e) => events.push(e))
  return events
}

describe('fake processing API: holding frames', () => {
  it('transcribing holds at 60% on computer audio, with its running job', async () => {
    api = createFakeProcessingApi('processing-transcribing', undefined, NOW)
    const m = await api.getMeeting('mtg_1')
    expect(m.status).toBe('transcribing')
    expect(m.tracks.map((t) => [t.track, t.state, t.percent])).toEqual([
      ['me', 'done', 100],
      ['others', 'running', 60]
    ])
    expect(await api.getJob(m.active_job_id ?? '')).toMatchObject({ kind: 'transcribe', stage: 'transcribing' })
    await vi.advanceTimersByTimeAsync(10_000)
    expect((await api.getMeeting('mtg_1')).tracks[1].percent).toBe(60)
  })

  it('writing summary has a summary job with no percentage and holds', async () => {
    api = createFakeProcessingApi('processing-writing-summary', undefined, NOW)
    const m = await api.getMeeting('mtg_1')
    expect(m.status).toBe('writing_summary')
    expect(await api.getJob(m.active_job_id ?? '')).toMatchObject({ kind: 'summary', stage: 'writing_summary', percent: null, tracks: null })
    await vi.advanceTimersByTimeAsync(20_000)
    expect((await api.getMeeting('mtg_1')).status).toBe('writing_summary')
  })

  it.each([
    ['processing-failed', 'WHISPER_OUT_OF_MEMORY'],
    ['processing-failed-silent', 'SILENT_RECORDING'],
    ['processing-failed-no-speech', 'NO_SPEECH'],
    ['processing-failed-recording-interrupted', 'RECORDING_INTERRUPTED'],
    ['processing-failed-recording-lost', 'RECORDING_INTERRUPTED'],
    ['processing-failed-transcription-interrupted', 'TRANSCRIPTION_INTERRUPTED'],
    ['processing-failed-disk-full', 'DISK_FULL']
  ] as const)('%s fails with %s and has no running job', async (scenario, code) => {
    api = createFakeProcessingApi(scenario, undefined, NOW)
    const m = await api.getMeeting('mtg_1')
    expect(m.status).toBe('transcription_failed')
    expect(m.error?.code).toBe(code)
    expect(m.active_job_id).toBeNull()
  })

  it('offline looks like a network failure, not an error body', async () => {
    api = createFakeProcessingApi('processing-offline', undefined, NOW)
    await expect(api.getMeeting('mtg_1')).rejects.toBeInstanceOf(TypeError)
  })
})

describe('fake processing API: running to the end', () => {
  it('a live transcription ends on Transcript ready and never starts a summary', async () => {
    api = createFakeProcessingApi('processing-transcribing-live', undefined, NOW)
    const events = record(api)
    await api.getMeeting('mtg_1')
    await vi.advanceTimersByTimeAsync(20_000)
    expect((await api.getMeeting('mtg_1')).status).toBe('transcript_ready')
    expect(events.at(-1)).toEqual({ type: 'meeting.updated', data: { meeting_id: 'mtg_1', status: 'transcript_ready' } })
    expect(events.some((e) => e.type === 'job.done' && e.data.kind === 'transcribe')).toBe(true)
    const progress = events.filter((e): e is Extract<ProcessingEvent, { type: 'job.progress' }> => e.type === 'job.progress').map((e) => e.data)
    expect(progress.some((j: Job) => j.kind === 'summary')).toBe(false)
    expect(progress.some((j: Job) => j.stage === 'merging')).toBe(true)
  })

  it('a live summary ends on Done', async () => {
    api = createFakeProcessingApi('processing-writing-summary-live', undefined, NOW)
    await api.getMeeting('mtg_1')
    await vi.advanceTimersByTimeAsync(5000)
    expect((await api.getMeeting('mtg_1')).status).toBe('done')
  })
})

describe('fake processing API: Try again', () => {
  it('keeps a track that already has words, runs the rest, and clears the error', async () => {
    api = createFakeProcessingApi('processing-failed', undefined, NOW)
    await api.getMeeting('mtg_1')
    await api.transcribe('mtg_1')
    const m = await api.getMeeting('mtg_1')
    expect(m.status).toBe('transcribing')
    expect(m.error).toBeNull()
    expect(m.tracks.map((t) => [t.track, t.state, t.percent])).toEqual([
      ['me', 'done', 100],
      ['others', 'pending', 0]
    ])
    await vi.advanceTimersByTimeAsync(20_000)
    expect((await api.getMeeting('mtg_1')).status).toBe('transcript_ready')
  })

  it('with the base model every track runs again, and the job says base', async () => {
    api = createFakeProcessingApi('processing-failed', undefined, NOW)
    await api.getMeeting('mtg_1')
    const { job_id } = await api.transcribe('mtg_1', { whisper_model: 'base' })
    expect((await api.getMeeting('mtg_1')).tracks.every((t) => t.state === 'pending')).toBe(true)
    expect((await api.getJob(job_id)).whisper_model).toBe('base')
  })

  it('transcribes a track that ended with 0 words again', async () => {
    api = createFakeProcessingApi('processing-failed-no-speech', undefined, NOW)
    await api.getMeeting('mtg_1')
    await api.transcribe('mtg_1')
    expect((await api.getMeeting('mtg_1')).tracks.every((t) => t.state === 'pending')).toBe(true)
  })

  it('refuses while transcribing (MEETING_BUSY) and when nothing was saved (INVALID_STATE)', async () => {
    api = createFakeProcessingApi('processing-transcribing', undefined, NOW)
    await api.getMeeting('mtg_1')
    await expect(api.transcribe('mtg_1')).rejects.toMatchObject({ code: 'MEETING_BUSY', status: 409 })
    api.dispose()
    api = createFakeProcessingApi('processing-failed-recording-lost', undefined, NOW)
    await api.getMeeting('mtg_1')
    await expect(api.transcribe('mtg_1')).rejects.toMatchObject({ code: 'INVALID_STATE' })
  })
})

describe('fake processing API: delete and the other fakes', () => {
  it('delete tells the source, and refuses while Tala is working', async () => {
    const source: MeetingSource = { find: vi.fn(async () => undefined), remove: vi.fn(async () => undefined) }
    api = createFakeProcessingApi('processing-failed-silent', source, NOW)
    await api.getMeeting('mtg_1')
    await api.deleteMeeting('mtg_1')
    expect(source.remove).toHaveBeenCalledWith('mtg_1')
    api.dispose()
    api = createFakeProcessingApi('processing-transcribing', source, NOW)
    await api.getMeeting('mtg_2')
    await expect(api.deleteMeeting('mtg_2')).rejects.toMatchObject({ code: 'MEETING_BUSY' })
  })

  it('follows the list in auto mode, and starts a meeting nobody knows from the beginning', async () => {
    const known = { title: 'Vendor call', started_at: '2026-11-27T16:00:00Z', duration_s: 2100, status: 'transcription_failed' as const }
    const source: MeetingSource = { find: async (id) => (id === 'known' ? known : undefined), remove: async () => undefined }
    api = createFakeProcessingApi('auto', source, NOW)
    expect(await api.getMeeting('known')).toMatchObject({ title: 'Vendor call', status: 'transcription_failed', duration_s: 2100 })
    const fresh = await api.getMeeting('new')
    expect(fresh.status).toBe('transcribing')
    expect(fresh.tracks.map((t) => t.percent)).toEqual([0, 0])
  })

  it('has no way to write a summary of its own: the one dev hook is the press on Generate summary', () => {
    api = createFakeProcessingApi('processing-transcribing', undefined, NOW)
    expect(Object.keys(api).filter((k) => /summary/i.test(k))).toEqual(['startSummary'])
  })

  it('startSummary moves a ready meeting to Writing summary and ends in Done; nothing else does', async () => {
    api = createFakeProcessingApi('auto', { find: async () => ({ title: 'A', started_at: '2026-11-27T16:00:00Z', duration_s: 600, status: 'transcript_ready' }), remove: async () => undefined }, NOW)
    expect((await api.getMeeting('m')).status).toBe('transcript_ready')
    vi.advanceTimersByTime(60_000)
    expect((await api.getMeeting('m')).status).toBe('transcript_ready')
    api.startSummary('m')
    expect((await api.getMeeting('m')).status).toBe('writing_summary')
    vi.advanceTimersByTime(5000)
    expect((await api.getMeeting('m')).status).toBe('done')
  })

  it('opens a meeting once when two reads arrive together (StrictMode), so timers are not doubled', async () => {
    api = createFakeProcessingApi('processing-transcribing-live', undefined, NOW)
    const [a, b] = await Promise.all([api.getMeeting('mtg_1'), api.getMeeting('mtg_1')])
    expect(a).toBe(b)
    expect(vi.getTimerCount()).toBe(1)
  })
})
