import type { MeetingEvent } from '../meeting-types'
import type { MeetingDirectory } from './fake-meeting-api'
import { createFakeMeetingApi, createFakePlayback, SCENARIO_MEETING_ID, type FakeMeetingApi } from './fake-meeting-api'

const NOW = new Date(2026, 10, 30, 18, 0)
let api: FakeMeetingApi
beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'], now: NOW }))
afterEach(() => {
  api.dispose()
  vi.useRealTimers()
})

const events = (a: FakeMeetingApi): MeetingEvent[] => {
  const out: MeetingEvent[] = []
  a.subscribe((e) => out.push(e))
  return out
}

describe('fake meeting API: the design frames', () => {
  it('Transcript ready: Budget check-in today, 22 min, no summary yet', async () => {
    api = createFakeMeetingApi('meeting-transcript-ready', undefined, NOW)
    const m = await api.getMeeting(SCENARIO_MEETING_ID)
    expect(m).toMatchObject({ title: 'Budget check-in', status: 'transcript_ready', duration_s: 1320, attendee_count: 3, has_summary: false, summary_markdown: null, summary_model_label: null, actions_missing_owner_or_due: null })
    expect(m.tracks.map((t) => t.words)).toEqual([1812, 2406])
    expect(m.files.map((f) => f.name)).toEqual(['mic.wav', 'computer.wav', 'transcript.txt'])
  })

  it('Summary: Weekly product sync is Done with the model label, never only the raw id on screen', async () => {
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    const m = await api.getMeeting(SCENARIO_MEETING_ID)
    expect(m).toMatchObject({ title: 'Weekly product sync', status: 'done', has_summary: true, duration_s: 2530, attendee_count: 6, summary_model_label: 'Claude Sonnet 5.5', actions_missing_owner_or_due: 2 })
    expect(m.summary_markdown?.startsWith('## Overview')).toBe(true)
    expect(m.tracks.map((t) => t.talk_s)).toEqual([1113, 1417])
    expect(m.files.map((f) => f.size_bytes)).toEqual([84_512_345, 84_512_345, 41_984, 6_144])
  })

  it('Summary failed: a timeout with its time, no summary, no summary.md', async () => {
    api = createFakeMeetingApi('meeting-summary-failed', undefined, NOW)
    const m = await api.getMeeting(SCENARIO_MEETING_ID)
    expect(m).toMatchObject({ title: 'Vendor call: Kestrel Audio', status: 'summary_failed', has_summary: false })
    expect(m.error).toMatchObject({ code: 'CLAUDE_TIMEOUT', details: { timeout_s: 180 } })
    expect(m.files.map((f) => f.name)).not.toContain('summary.md')
  })

  it('Regenerate failed: the earlier summary stays while the status is Summary failed', async () => {
    api = createFakeMeetingApi('meeting-regenerate-failed', undefined, NOW)
    const m = await api.getMeeting(SCENARIO_MEETING_ID)
    expect(m).toMatchObject({ status: 'summary_failed', has_summary: true })
    expect(m.summary_markdown).toContain('## Overview')
  })

  it('the transcript has the design counts: 214 lines, 96 from Me and 118 from Others, in time order', async () => {
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    const { segments, whisper_model } = await api.getTranscript(SCENARIO_MEETING_ID)
    expect(whisper_model).toBe('small')
    expect(segments).toHaveLength(214)
    expect(segments.filter((s) => s.speaker === 'me')).toHaveLength(96)
    expect(segments.filter((s) => s.speaker === 'others')).toHaveLength(118)
    expect(segments.map((s) => s.start_s)).toEqual([...segments.map((s) => s.start_s)].sort((a, b) => a - b))
    expect(Math.max(...segments.map((s) => s.end_s))).toBeLessThan(2530)
  })

  it('the offline scenario fails like a backend that is not running', async () => {
    api = createFakeMeetingApi('meeting-offline', undefined, NOW)
    await expect(api.getMeeting(SCENARIO_MEETING_ID)).rejects.toThrow(TypeError)
  })
})

describe('fake meeting API: summary only on request', () => {
  it('opens, reads and waits without ever starting a summary or setting a timer', async () => {
    api = createFakeMeetingApi('meeting-transcript-ready', undefined, NOW)
    const seen = events(api)
    await api.getMeeting(SCENARIO_MEETING_ID)
    await api.getTranscript(SCENARIO_MEETING_ID)
    vi.advanceTimersByTime(60_000)
    expect((await api.getMeeting(SCENARIO_MEETING_ID)).status).toBe('transcript_ready')
    expect(seen).toEqual([])
    expect(vi.getTimerCount()).toBe(0)
  })

  it('requestSummary moves to Writing summary, then Done with a summary, and says so with events', async () => {
    api = createFakeMeetingApi('meeting-transcript-ready', undefined, NOW)
    const seen = events(api)
    await api.getMeeting(SCENARIO_MEETING_ID)
    await api.requestSummary(SCENARIO_MEETING_ID)
    expect((await api.getMeeting(SCENARIO_MEETING_ID)).status).toBe('writing_summary')
    vi.advanceTimersByTime(4000)
    const done = await api.getMeeting(SCENARIO_MEETING_ID)
    expect(done).toMatchObject({ status: 'done', has_summary: true })
    expect(seen.map((e) => e.type)).toEqual(['meeting.updated', 'job.done', 'meeting.updated'])
  })

  it('refuses a second request while it is writing, and without an API key', async () => {
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    await api.requestSummary(SCENARIO_MEETING_ID)
    await expect(api.requestSummary(SCENARIO_MEETING_ID)).rejects.toMatchObject({ code: 'MEETING_BUSY', status: 409 })
    api.dispose()
    api = createFakeMeetingApi('meeting-needs-api-key', undefined, NOW)
    await expect(api.requestSummary(SCENARIO_MEETING_ID)).rejects.toMatchObject({ code: 'API_KEY_MISSING', status: 409 })
    expect((await api.getMeeting(SCENARIO_MEETING_ID)).status).toBe('done')
  })

  it('in auto mode it asks the directory, which owns the status', async () => {
    const find = vi.fn<MeetingDirectory['find']>(async () => ({ title: 'Sprint planning', started_at: '2026-11-28T10:00:00Z', duration_s: 4320, attendee_count: 3, status: 'transcript_ready' }))
    const requestSummary = vi.fn<MeetingDirectory['requestSummary']>(async () => undefined)
    api = createFakeMeetingApi('auto', { find, requestSummary, update: async () => undefined, remove: async () => undefined }, NOW)
    expect(await api.getMeeting('mtg_1')).toMatchObject({ title: 'Sprint planning', status: 'transcript_ready', attendee_count: 3 })
    await api.requestSummary('mtg_1')
    expect(requestSummary).toHaveBeenCalledWith('mtg_1')
  })

  it('keeps the unknown meeting a 404', async () => {
    api = createFakeMeetingApi('auto', { find: async () => undefined, requestSummary: async () => undefined, update: async () => undefined, remove: async () => undefined }, NOW)
    await expect(api.getMeeting('nope')).rejects.toMatchObject({ code: 'NOT_FOUND', status: 404 })
  })
})

describe('fake meeting API: edit, export, delete', () => {
  it('PATCH keeps the new details, counts people again, and turns an empty title into Meeting', async () => {
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    expect(await api.patchMeeting(SCENARIO_MEETING_ID, { attendees: 'A, B' })).toMatchObject({ attendees: 'A, B', attendee_count: 2 })
    expect((await api.patchMeeting(SCENARIO_MEETING_ID, { title: '  ' })).title).toBe('Meeting')
    expect((await api.getMeeting(SCENARIO_MEETING_ID)).title).toBe('Meeting')
  })

  it('PATCH checks the limits and answers VALIDATION_ERROR with the field', async () => {
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    await expect(api.patchMeeting(SCENARIO_MEETING_ID, { title: 'x'.repeat(201) })).rejects.toMatchObject({ code: 'VALIDATION_ERROR', status: 422, details: { fields: { title: expect.any(String) } } })
  })

  it('the edit-fails scenario fails the save and keeps the old details', async () => {
    api = createFakeMeetingApi('meeting-edit-fails', undefined, NOW)
    await expect(api.patchMeeting(SCENARIO_MEETING_ID, { title: 'New' })).rejects.toMatchObject({ code: 'INTERNAL_ERROR' })
    expect((await api.getMeeting(SCENARIO_MEETING_ID)).title).toBe('Weekly product sync')
  })

  it('export follows the contract: md, docx and pdf need a summary, txt needs a transcript, and the file is named like the folder', async () => {
    api = createFakeMeetingApi('meeting-transcript-ready', undefined, NOW)
    await expect(api.exportMeeting(SCENARIO_MEETING_ID, 'md')).rejects.toMatchObject({ code: 'INVALID_STATE' })
    await expect(api.saveExportToFolder(SCENARIO_MEETING_ID)).rejects.toMatchObject({ code: 'INVALID_STATE' })
    expect(await api.exportMeeting(SCENARIO_MEETING_ID, 'txt')).toEqual({ file_name: expect.stringMatching(/^\d{4}-\d{2}-\d{2} 1530 Budget check-in\.txt$/) })
    api.dispose()
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    expect(await api.exportMeeting(SCENARIO_MEETING_ID, 'md')).toEqual({ file_name: '2026-11-24 1000 Weekly product sync.md' })
    expect((await api.saveExportToFolder(SCENARIO_MEETING_ID)).files.map((f) => f.name)).toEqual(['summary.docx', 'summary.txt'])
  })

  it('delete says so with an event and then the meeting is gone, but not while Tala is writing', async () => {
    const remove = vi.fn<MeetingDirectory['remove']>(async () => undefined)
    api = createFakeMeetingApi('auto', { find: async () => ({ title: 'T', started_at: '2026-11-28T10:00:00Z', duration_s: 600, attendee_count: 1, status: 'writing_summary' }), requestSummary: async () => undefined, update: async () => undefined, remove }, NOW)
    await expect(api.deleteMeeting('m')).rejects.toMatchObject({ code: 'MEETING_BUSY' })
    api.dispose()
    api = createFakeMeetingApi('meeting-summary', undefined, NOW)
    const seen = events(api)
    await api.deleteMeeting(SCENARIO_MEETING_ID)
    expect(seen).toEqual([{ type: 'meeting.deleted', data: { meeting_id: SCENARIO_MEETING_ID } }])
    await expect(api.getMeeting(SCENARIO_MEETING_ID)).rejects.toMatchObject({ status: 404 })
  })
})

describe('fake playback', () => {
  it('plays a clock: the position moves while playing, stops at the end, and seeking stays inside the meeting', () => {
    const p = createFakePlayback(10)
    const seen: number[] = []
    p.subscribe((s) => seen.push(s.position_s))
    p.play()
    vi.advanceTimersByTime(1000)
    expect(p.getState()).toMatchObject({ playing: true, position_s: 1 })
    p.setRate(2)
    vi.advanceTimersByTime(1000)
    expect(p.getState().position_s).toBe(3)
    p.pause()
    vi.advanceTimersByTime(5000)
    expect(p.getState()).toMatchObject({ playing: false, position_s: 3 })
    p.seek(999)
    expect(p.getState().position_s).toBe(10)
    p.seek(-4)
    expect(p.getState().position_s).toBe(0)
    p.seek(9.5)
    p.play()
    vi.advanceTimersByTime(2000)
    expect(p.getState()).toMatchObject({ playing: false, position_s: 10 })
    p.dispose()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('opens at 14:02 in a scenario, like the design, and at the start otherwise', () => {
    api = createFakeMeetingApi('meeting-audio', undefined, NOW)
    expect(api.openPlayback(SCENARIO_MEETING_ID, 2530).getState().position_s).toBe(842)
    expect(api.openPlayback('mtg_other', 2530).getState().position_s).toBe(0)
  })
})

describe('fake playback: release and dispose', () => {
  it('release pauses, and playing again carries on from the same position', () => {
    const p = createFakePlayback(100, 10)
    p.play()
    vi.advanceTimersByTime(2000)
    p.release()
    expect(p.getState()).toMatchObject({ playing: false, position_s: 12 })
    p.play()
    vi.advanceTimersByTime(1000)
    expect(p.getState().position_s).toBe(13)
    p.dispose()
  })
})
