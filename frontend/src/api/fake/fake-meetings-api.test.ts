import { ApiError } from '../types'
import { createFakeMeetingsApi, type FakeMeetingsApi } from './fake-meetings-api'

const NOW = new Date(2026, 10, 27, 18, 0)
let api: FakeMeetingsApi

afterEach(() => api.dispose())

describe('fake meetings API', () => {
  it('lists the eight meetings of the design, newest first, adding up to 5 h 35 min', async () => {
    api = createFakeMeetingsApi('meetings', NOW)
    const items = await api.listMeetings()
    expect(items).toHaveLength(8)
    expect(items.map((m) => m.title).slice(0, 3)).toEqual(['Budget check-in', 'Hiring sync: QA lead', '1:1 with Priya'])
    expect(items.reduce((sum, m) => sum + m.duration_s, 0)).toBe(335 * 60)
    const times = items.map((m) => Date.parse(m.started_at))
    expect(times).toEqual([...times].sort((a, b) => b - a))
    expect(Object.keys(items[0]).sort()).toEqual(['attendee_count', 'duration_s', 'has_summary', 'id', 'started_at', 'status', 'title'])
  })

  it('returns nothing in the empty scenario', async () => {
    api = createFakeMeetingsApi('meetings-empty', NOW)
    expect(await api.listMeetings()).toEqual([])
  })

  it('has every status the list shows, long titles and many rows in the many scenario', async () => {
    api = createFakeMeetingsApi('meetings-many', NOW)
    const items = await api.listMeetings()
    expect(items.length).toBeGreaterThan(50)
    expect(new Set(items.map((m) => m.status))).toEqual(
      new Set(['recording', 'stopping', 'transcribing', 'transcription_failed', 'transcript_ready', 'writing_summary', 'summary_failed', 'done'])
    )
    expect(Math.max(...items.map((m) => m.title.length))).toBeGreaterThan(100)
  })

  it('searches whole words, with the last word as a prefix', async () => {
    api = createFakeMeetingsApi('meetings', NOW)
    expect((await api.listMeetings({ q: 'sync' })).map((m) => m.title)).toEqual(['Hiring sync: QA lead', 'Weekly product sync'])
    expect((await api.listMeetings({ q: 'BUDG' })).map((m) => m.title)).toEqual(['Budget check-in'])
    expect((await api.listMeetings({ q: 'weekly prod' })).map((m) => m.title)).toEqual(['Weekly product sync'])
    expect(await api.listMeetings({ q: 'zebra' })).toEqual([])
    // FTS syntax has no effect.
    expect(await api.listMeetings({ q: '"sync" OR *' })).toEqual([])
  })

  it('filters by status', async () => {
    api = createFakeMeetingsApi('meetings', NOW)
    expect((await api.listMeetings({ status: 'transcript_ready' })).map((m) => m.title)).toEqual(['Hiring sync: QA lead'])
  })

  it('writes a summary only when asked, then reports meeting.updated', async () => {
    vi.useFakeTimers()
    try {
      api = createFakeMeetingsApi('meetings', NOW)
      const events: string[] = []
      api.subscribeMeetings((e) => events.push(`${e.data.status}`))
      const [, ready] = await api.listMeetings()
      expect(ready.status).toBe('transcript_ready')
      await api.requestSummary(ready.id)
      expect((await api.listMeetings()).find((m) => m.id === ready.id)?.status).toBe('writing_summary')
      await vi.advanceTimersByTimeAsync(3000)
      expect((await api.listMeetings()).find((m) => m.id === ready.id)?.status).toBe('done')
      expect(events).toEqual(['writing_summary', 'done'])
    } finally {
      vi.useRealTimers()
    }
  })

  it('answers MEETING_BUSY while a meeting is working, INVALID_STATE without a transcript, NOT_FOUND for an unknown one', async () => {
    api = createFakeMeetingsApi('meetings-many', NOW)
    const items = await api.listMeetings()
    for (const status of ['recording', 'stopping', 'transcribing', 'writing_summary'] as const) {
      const row = items.find((m) => m.status === status)
      await expect(api.requestSummary(row?.id ?? ''), status).rejects.toMatchObject({ code: 'MEETING_BUSY', status: 409 })
    }
    const failed = items.find((m) => m.status === 'transcription_failed')
    await expect(api.requestSummary(failed?.id ?? '')).rejects.toMatchObject({ code: 'INVALID_STATE', status: 409 })
    const error = await api.requestSummary('mtg_nope').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code: 'NOT_FOUND' })
  })

  it('rejects like a failed network call when the backend is offline', async () => {
    api = createFakeMeetingsApi('meetings-offline', NOW)
    await expect(api.listMeetings()).rejects.toBeInstanceOf(TypeError)
  })
})
