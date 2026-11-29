import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MEETING, stubApi, type StubApi } from '@/test/stub-api'
import { RecordScreen } from './record-screen'

const CONSENT = { name: /told everyone in the meeting/ }
const stopped = { type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason: 'user', job_id: 'job_1' } } as const

async function recording(api: StubApi) {
  const user = userEvent.setup()
  render(<RecordScreen api={api} />)
  await user.click(await screen.findByRole('checkbox', CONSENT))
  await user.click(screen.getByRole('button', { name: 'Start recording' }))
  await screen.findByRole('timer')
  return user
}

describe('loading', () => {
  it('shows nothing until the backend says whether a recording is running', async () => {
    const api = stubApi()
    let answer: (v: null) => void = () => undefined
    api.getCurrentRecording.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)))
    render(<RecordScreen api={api} />)
    expect(screen.queryByRole('checkbox', CONSENT)).not.toBeInTheDocument()
    await act(async () => answer(null))
    expect(await screen.findByRole('checkbox', CONSENT)).toBeInTheDocument()
  })
})

describe('Stop recording', () => {
  it('asks the backend once when clicked twice', async () => {
    const api = stubApi()
    api.stopRecording.mockImplementation(() => new Promise(() => undefined))
    const user = await recording(api)
    await user.dblClick(screen.getByRole('button', { name: 'Stop recording' }))
    expect(api.stopRecording).toHaveBeenCalledTimes(1)
  })

  it('can be tried again after a failure', async () => {
    const api = stubApi()
    api.stopRecording.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const user = await recording(api)
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(api.stopRecording).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('Saving audio')).toBeInTheDocument()
  })
})

describe('notes are never lost', () => {
  it('saves pending notes at once when Stop is pressed, before the one-second wait', async () => {
    const api = stubApi()
    const user = await recording(api)
    await user.type(screen.getByLabelText('Notes'), 'Hold the budget')
    expect(api.patchMeeting).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    await waitFor(() => expect(api.patchMeeting).toHaveBeenCalledWith(MEETING.id, { notes: expect.stringContaining('Hold the budget') }))
  })

  it('keeps the text and says so when the last save fails, then leaves once a retry works', async () => {
    const api = stubApi()
    const user = await recording(api)
    await user.type(screen.getByLabelText('Notes'), ' final')
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    act(() => api.emit(stopped))

    expect(await screen.findByText("Tala couldn't save your notes")).toBeInTheDocument()
    expect((screen.getByLabelText('Notes') as HTMLTextAreaElement).value).toContain('final')

    api.patchMeeting.mockResolvedValue(MEETING)
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('checkbox', CONSENT)).toBeInTheDocument()
  })

  it('does not clear the form before the last save is done', async () => {
    const api = stubApi()
    const user = await recording(api)
    await user.type(screen.getByLabelText('Notes'), ' more')
    let finishSave: () => void = () => undefined
    api.patchMeeting.mockImplementationOnce(() => new Promise((resolve) => (finishSave = () => resolve(MEETING))))
    act(() => api.emit(stopped))
    expect(screen.queryByRole('checkbox', CONSENT)).not.toBeInTheDocument()
    await act(async () => finishSave())
    expect(await screen.findByRole('checkbox', CONSENT)).toBeInTheDocument()
  })

  it('shows the recording as stopped, not as saving, when the notes still fail after the audio is saved', async () => {
    const api = stubApi()
    const user = await recording(api)
    await user.type(screen.getByLabelText('Notes'), ' last words')
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    act(() => api.emit(stopped))

    expect(await screen.findByText("Tala couldn't save your notes")).toBeInTheDocument()
    expect(screen.getAllByText('Audio saved').length).toBeGreaterThan(0)
    expect(screen.queryByText('Saving audio')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Stop recording|Stopping/ })).not.toBeInTheDocument()
  })

  it('lets the user copy the notes and then leave without saving them', async () => {
    const api = stubApi()
    const user = await recording(api)
    await user.type(screen.getByLabelText('Notes'), ' keep this')
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    act(() => api.emit(stopped))
    await screen.findByText("Tala couldn't save your notes")

    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined)
    await user.click(screen.getByRole('button', { name: 'Copy notes' }))
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('keep this'))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Continue without saving' }))
    expect(await screen.findByRole('checkbox', CONSENT)).toBeInTheDocument()
  })

  it('says so when the notes could not be copied', async () => {
    const api = stubApi()
    const user = await recording(api)
    await user.type(screen.getByLabelText('Notes'), ' keep this')
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    act(() => api.emit(stopped))
    await screen.findByText("Tala couldn't save your notes")

    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new DOMException('Write permission denied.', 'NotAllowedError'))
    await user.click(screen.getByRole('button', { name: 'Copy notes' }))
    expect(await screen.findByText(/Tala couldn't copy them/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copied' })).not.toBeInTheDocument()
  })
})
