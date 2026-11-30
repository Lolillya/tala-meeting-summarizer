import '@testing-library/jest-dom/vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MEETING, stubApi, type StubApi } from '@/test/stub-api'
import { RecordScreen } from './record-screen'

const stopped = (reason: 'user' | 'disk_full') => ({ type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason, job_id: 'job_1' } }) as const

async function recording(api: StubApi) {
  const onStopped = vi.fn()
  const user = userEvent.setup()
  const view = render(<RecordScreen api={api} onStopped={onStopped} active />)
  await user.click(await screen.findByRole('checkbox', { name: /told everyone in the meeting/ }))
  await user.click(screen.getByRole('button', { name: 'Start recording' }))
  await screen.findByRole('timer')
  return { user, onStopped, view }
}

describe('after Stop', () => {
  it('hands the meeting to the app once the audio is saved, and not before', async () => {
    const api = stubApi()
    const { user, onStopped } = await recording(api)
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(onStopped).not.toHaveBeenCalled()
    act(() => api.emit(stopped('user')))
    await waitFor(() => expect(onStopped).toHaveBeenCalledWith(MEETING.id, 'user'))
    expect(onStopped).toHaveBeenCalledTimes(1)
  })

  it('says when the recording stopped because the disk was full', async () => {
    const api = stubApi()
    const { onStopped } = await recording(api)
    act(() => api.emit(stopped('disk_full')))
    await waitFor(() => expect(onStopped).toHaveBeenCalledWith(MEETING.id, 'disk_full'))
  })

  it('waits for the notes to be saved first, so no text is lost', async () => {
    const api = stubApi()
    const { user, onStopped } = await recording(api)
    await user.type(screen.getByLabelText('Notes'), ' last words')
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    act(() => api.emit(stopped('user')))
    await screen.findByText("Tala couldn't save your notes")
    expect(onStopped).not.toHaveBeenCalled()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Continue without saving' }))
    await waitFor(() => expect(onStopped).toHaveBeenCalledTimes(1))
  })

  it("doesn't pull the user away from another screen", async () => {
    const api = stubApi()
    const { view, onStopped } = await recording(api)
    view.rerender(<RecordScreen api={api} onStopped={onStopped} active={false} />)
    act(() => api.emit(stopped('user')))
    await waitFor(() => expect(screen.getByRole('checkbox', { name: /told everyone in the meeting/ })).toBeInTheDocument())
    expect(onStopped).not.toHaveBeenCalled()
  })

  it('says "Audio saved" once on the screen', async () => {
    const api = stubApi()
    const { user } = await recording(api)
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    await user.type(screen.getByLabelText('Notes'), 'x')
    act(() => api.emit(stopped('user')))
    await screen.findByText("Tala couldn't save your notes")
    expect(screen.getAllByText('Audio saved')).toHaveLength(1)
  })
})
