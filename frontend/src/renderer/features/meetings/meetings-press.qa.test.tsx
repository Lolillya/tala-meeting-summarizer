import { act, fireEvent, render, screen } from '@testing-library/react'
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
  has_summary: false
})

function stub() {
  const listeners = new Set<(e: MeetingUpdatedEvent) => void>()
  const api = {
    listMeetings: vi.fn<MeetingsApi['listMeetings']>(async () => [item('mtg_1', 'Hiring sync', 'transcript_ready')]),
    requestSummary: vi.fn<MeetingsApi['requestSummary']>(async () => ({ job_id: 'job_1' })),
    subscribeMeetings: vi.fn<MeetingsApi['subscribeMeetings']>((l) => {
      listeners.add(l)
      return () => listeners.delete(l)
    })
  }
  return { api, emit: (e: MeetingUpdatedEvent) => listeners.forEach((l) => l(e)) }
}

const rowOf = (): HTMLElement => screen.getByRole('button', { name: 'Hiring sync' }).closest('tr') as HTMLElement

describe('Write summary presses', () => {
  it('a double click requests one summary, and the row shows Writing summary at once', async () => {
    const { api } = stub()
    api.requestSummary.mockImplementation(() => new Promise(() => undefined))
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.dblClick(await screen.findByRole('button', { name: 'Write summary: Hiring sync' }))
    expect(api.requestSummary).toHaveBeenCalledTimes(1)
    expect(rowOf()).toHaveTextContent('Writing summary')
    expect(rowOf()).not.toHaveTextContent('Transcript ready')
    expect(screen.queryByRole('button', { name: 'Write summary: Hiring sync' })).not.toBeInTheDocument()
  })

  it('a failed request puts the row back and shows the alert', async () => {
    const { api } = stub()
    api.requestSummary.mockRejectedValueOnce(new ApiError(409, { code: 'API_KEY_MISSING', message: 'Add your Claude API key in Settings to write summaries.', details: {} }))
    const user = userEvent.setup()
    render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
    await user.click(await screen.findByRole('button', { name: 'Write summary: Hiring sync' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala couldn't start the summary")
    expect(rowOf()).toHaveTextContent('Transcript ready')
    expect(screen.getByRole('button', { name: 'Write summary: Hiring sync' })).toBeEnabled()
  })

  it('a refresh after meeting.updated goes out at once, and typing in search still waits about 250 ms', async () => {
    vi.useFakeTimers()
    try {
      const { api, emit } = stub()
      render(<MeetingsScreen api={api} onNewRecording={() => undefined} />)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      const first = api.listMeetings.mock.calls.length
      act(() => emit({ type: 'meeting.updated', data: { meeting_id: 'mtg_1', status: 'transcript_ready' } }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(api.listMeetings.mock.calls.length).toBe(first + 1)

      fireEvent.change(screen.getByRole('searchbox', { name: 'Search meetings' }), { target: { value: 'sy' } })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(200)
      })
      expect(api.listMeetings.mock.calls.length).toBe(first + 1)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(100)
      })
      expect(api.listMeetings.mock.calls.length).toBe(first + 2)
    } finally {
      vi.useRealTimers()
    }
  })
})
