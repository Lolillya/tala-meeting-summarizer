import { ApiError, createFakeMeetingsApi, type FakeMeetingsApi, type MeetingStatus } from '@api'

let api: FakeMeetingsApi
afterEach(() => api.dispose())

// Contract §4 (Summary): NOT_FOUND, then MEETING_BUSY, then INVALID_STATE; only transcript_ready, summary_failed and done may write.
describe('requestSummary follows the contract', () => {
  it.each([
    ['recording', 'MEETING_BUSY'],
    ['stopping', 'MEETING_BUSY'],
    ['transcribing', 'MEETING_BUSY'],
    ['writing_summary', 'MEETING_BUSY'],
    ['transcription_failed', 'INVALID_STATE']
  ] as [MeetingStatus, string][])('%s is refused with %s (409) and details.status', async (status, code) => {
    api = createFakeMeetingsApi('meetings-many')
    const row = (await api.listMeetings()).find((m) => m.status === status)
    expect(row, `no ${status} row in the many scenario`).toBeDefined()
    const error = await api.requestSummary(row!.id).catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code, status: 409, details: { status } })
    expect((await api.listMeetings()).find((m) => m.id === row!.id)?.status).toBe(status)
  })

  it.each(['transcript_ready', 'summary_failed', 'done'] as MeetingStatus[])('%s is accepted and moves to writing_summary', async (status) => {
    api = createFakeMeetingsApi('meetings-many')
    const row = (await api.listMeetings()).find((m) => m.status === status)!
    expect(Object.keys(await api.requestSummary(row.id))).toEqual(['job_id'])
    expect((await api.listMeetings()).find((m) => m.id === row.id)?.status).toBe('writing_summary')
  })

  it('an unknown meeting is NOT_FOUND (404)', async () => {
    api = createFakeMeetingsApi('meetings')
    await expect(api.requestSummary('mtg_' + 'e'.repeat(32))).rejects.toMatchObject({ code: 'NOT_FOUND', status: 404 })
  })
})
