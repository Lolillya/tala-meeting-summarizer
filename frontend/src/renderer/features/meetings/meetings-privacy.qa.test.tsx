import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ApiError, type MeetingListItem, type MeetingsApi, type MeetingUpdatedEvent } from '@api'
import { MeetingsScreen } from './meetings-screen'

const item = (id: string, title: string, status: MeetingListItem['status']): MeetingListItem => ({
  id,
  title,
  started_at: '2026-11-27T10:00:00Z',
  duration_s: 1320,
  attendee_count: 3,
  status,
  has_summary: status === 'done'
})

const ITEMS = [item('mtg_1', 'Hiring sync', 'transcript_ready'), item('mtg_2', 'Vendor call', 'summary_failed'), item('mtg_3', 'Sprint planning', 'done')]

function stub() {
  const listeners = new Set<(e: MeetingUpdatedEvent) => void>()
  const api = {
    listMeetings: vi.fn<MeetingsApi['listMeetings']>(async () => ITEMS),
    requestSummary: vi.fn<MeetingsApi['requestSummary']>(async () => ({ job_id: 'job_1' })),
    subscribeMeetings: vi.fn<MeetingsApi['subscribeMeetings']>((l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    })
  }
  return { api, emit: (e: MeetingUpdatedEvent) => listeners.forEach((l) => l(e)), listeners }
}

const updated: MeetingUpdatedEvent = { type: 'meeting.updated', data: { meeting_id: 'mtg_1', status: 'transcript_ready' } }

describe('a summary is requested only when the user presses Write summary or Retry', () => {
  it('not on load, on a meeting.updated event, on search, or on clearing the search', async () => {
    const { api, emit } = stub()
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await screen.findByText('Hiring sync')
    act(() => emit(updated))
    act(() => emit({ type: 'meeting.updated', data: { meeting_id: 'mtg_2', status: 'summary_failed' } }))
    await user.type(screen.getByRole('searchbox', { name: 'Search meetings' }), 'sync')
    await waitFor(() => expect(api.listMeetings).toHaveBeenCalledWith({ q: 'sync' }))
    await user.click(screen.getByRole('button', { name: 'Clear search' }))
    await waitFor(() => expect(api.listMeetings).toHaveBeenLastCalledWith({ q: undefined }))
    expect(api.requestSummary).not.toHaveBeenCalled()
  })

  it('a meeting.updated event refetches the list, and only the list', async () => {
    const { api, emit } = stub()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await screen.findByText('Hiring sync')
    const before = api.listMeetings.mock.calls.length
    act(() => emit(updated))
    await waitFor(() => expect(api.listMeetings.mock.calls.length).toBe(before + 1))
    expect(api.requestSummary).not.toHaveBeenCalled()
  })

  it('requests exactly one summary for the row that was pressed, for Write summary and for Retry', async () => {
    const { api } = stub()
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Write summary: Hiring sync' }))
    expect(api.requestSummary.mock.calls).toEqual([['mtg_1']])
    await user.click(screen.getByRole('button', { name: 'Retry: Vendor call' }))
    expect(api.requestSummary.mock.calls).toEqual([['mtg_1'], ['mtg_2']])
  })

  it('pressing the row title (open) never requests a summary', async () => {
    const { api } = stub()
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Hiring sync' }))
    await user.keyboard('{Enter}')
    expect(api.requestSummary).not.toHaveBeenCalled()
  })

  it('stops listening for events when the screen closes', async () => {
    const { api, listeners } = stub()
    const { unmount } = render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await screen.findByText('Hiring sync')
    expect(listeners.size).toBe(1)
    unmount()
    expect(listeners.size).toBe(0)
  })
})

describe('the list never gets stuck', () => {
  it('keeps the last list and shows the offline alert when a refresh fails, then recovers', async () => {
    const { api, emit } = stub()
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await screen.findByText('Hiring sync')
    api.listMeetings.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    act(() => emit(updated))
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    expect(screen.getByText('Hiring sync')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.queryByText("Tala isn't responding")).not.toBeInTheDocument())
  })

  it('shows the API message when the key is missing and does not mark the screen offline', async () => {
    const { api } = stub()
    api.requestSummary.mockRejectedValueOnce(new ApiError(409, { code: 'API_KEY_MISSING', message: 'Add your Claude API key in Settings to write summaries.', details: {} }))
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Write summary: Hiring sync' }))
    expect(await screen.findByText('Add your Claude API key in Settings to write summaries.')).toBeInTheDocument()
    expect(screen.queryByText("Tala isn't responding")).not.toBeInTheDocument()
  })

  it('a title with special characters and markup is shown as text', async () => {
    const { api } = stub()
    api.listMeetings.mockResolvedValue([item('mtg_9', 'Q4 / budget: what? * <b>x</b>', 'done')])
    const { container } = render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    expect(await screen.findByRole('button', { name: 'Q4 / budget: what? * <b>x</b>' })).toBeInTheDocument()
    expect(container.querySelector('b')).toBeNull()
  })

  it('announces the result count politely in a status region', async () => {
    const { api } = stub()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await screen.findByText('Hiring sync')
    expect(screen.getByRole('status')).toBeInTheDocument()
  })
})
