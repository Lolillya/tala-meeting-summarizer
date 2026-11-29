import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { apiError, MEETING, OK_DEVICES, stubApi, type StubApi } from '@/test/stub-api'
import { RecordScreen } from './record-screen'

const CONSENT = { name: /told everyone in the meeting/ }
const started = (warnings: { code: 'MIC_SILENT'; message: string }[] = []) => ({
  meeting_id: MEETING.id,
  started_at: new Date().toISOString(),
  consent_confirmed_at: new Date().toISOString(),
  tracks: ['me', 'others'] as ('me' | 'others')[],
  warnings
})

async function ready(api: StubApi) {
  const user = userEvent.setup()
  render(<RecordScreen api={api} />)
  await screen.findByRole('checkbox', CONSENT)
  await waitFor(() => expect(api.getDevices).toHaveBeenCalled())
  return user
}

async function startRecording(api: StubApi, user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('checkbox', CONSENT))
  await user.click(screen.getByRole('button', { name: 'Start recording' }))
  await screen.findByRole('timer')
  expect(api.startRecording).toHaveBeenCalledTimes(1)
}

describe('consent', () => {
  it('never calls startRecording without consent: button, Enter in a field, double click', async () => {
    const api = stubApi()
    const user = await ready(api)
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await user.type(screen.getByLabelText('Title'), 'Weekly{Enter}')
    await user.type(screen.getByLabelText('Attendees'), 'Ken{Enter}')
    await user.dblClick(screen.getByRole('button', { name: 'Start recording' }))
    expect(api.startRecording).not.toHaveBeenCalled()
  })

  it('takes consent back when the box is unticked', async () => {
    const api = stubApi()
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeEnabled()
    await user.click(screen.getByRole('checkbox', CONSENT))
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled()
    expect(api.startRecording).not.toHaveBeenCalled()
  })

  it('sends consent_confirmed: true exactly once even on a double click', async () => {
    const api = stubApi()
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.dblClick(screen.getByRole('button', { name: 'Start recording' }))
    await screen.findByRole('timer')
    expect(api.startRecording).toHaveBeenCalledTimes(1)
    expect(api.startRecording).toHaveBeenCalledWith(expect.objectContaining({ consent_confirmed: true }))
  })

  it('asks for consent again for the next recording', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    api.emit({ type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason: 'user', job_id: null } })
    expect(await screen.findByRole('checkbox', CONSENT)).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled()
  })

  it('works with the keyboard alone', async () => {
    const api = stubApi()
    const user = await ready(api)
    screen.getByRole('checkbox', CONSENT).focus()
    await user.keyboard(' ')
    expect(screen.getByRole('checkbox', CONSENT)).toBeChecked()
    screen.getByRole('button', { name: 'Start recording' }).focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('timer')).toBeInTheDocument()
  })

  it('shows what the backend says if it refuses with CONSENT_REQUIRED, and stays on the ready screen', async () => {
    const api = stubApi()
    api.startRecording.mockRejectedValueOnce(apiError(400, 'CONSENT_REQUIRED', 'Confirm that everyone in the meeting has been told it is being recorded.'))
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Confirm that everyone in the meeting has been told')
    expect(screen.queryByRole('timer')).not.toBeInTheDocument()
  })
})

describe('recording', () => {
  it('passes a title with / : ? * through unchanged', async () => {
    const api = stubApi()
    const user = await ready(api)
    const title = 'Q4 / budget: what? * "final"'
    await user.type(screen.getByLabelText('Title'), title)
    await startRecording(api, user)
    expect(api.startRecording).toHaveBeenCalledWith(expect.objectContaining({ title }))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(title)
  })

  it('names an untitled recording "Meeting"', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Meeting')
  })

  it('fills the meters from live levels and shows no sound as an empty bar', async () => {
    const api = stubApi()
    await ready(api)
    act(() => api.emit({ type: 'audio.levels', data: { source: 'soundcheck', me: 0.5, others: 0 } }))
    expect(screen.getByRole('meter', { name: 'Your mic level' })).toHaveAttribute('aria-valuenow', '50')
    expect(screen.getByRole('meter', { name: 'Computer audio level' })).toHaveAttribute('aria-valuenow', '0')
    expect(screen.getByText('No sound yet. Play a video or join your call to test it.')).toBeInTheDocument()
    act(() => api.emit({ type: 'audio.levels', data: { source: 'soundcheck', me: 0.5, others: 0.4 } }))
    expect(screen.queryByText(/No sound yet/)).not.toBeInTheDocument()
  })

  it('clamps an out-of-range level', async () => {
    const api = stubApi()
    await ready(api)
    act(() => api.emit({ type: 'audio.levels', data: { source: 'soundcheck', me: 7, others: -1 } }))
    expect(screen.getByRole('meter', { name: 'Your mic level' })).toHaveAttribute('aria-valuenow', '100')
    expect(screen.getByRole('meter', { name: 'Computer audio level' })).toHaveAttribute('aria-valuenow', '0')
  })

  it('shows the silent-mic alert when the warning event arrives, once', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    const warning = { code: 'MIC_SILENT', message: 'Your mic is silent.' } as const
    act(() => api.emit({ type: 'recording.warning', data: { meeting_id: MEETING.id, warning } }))
    act(() => api.emit({ type: 'recording.warning', data: { meeting_id: MEETING.id, warning } }))
    expect(await screen.findAllByRole('alert')).toHaveLength(1)
    expect(screen.getByRole('alert')).toHaveTextContent('Your mic is silent')
  })

  it('picks up a recording that is already running after a reload', async () => {
    const api = stubApi({
      current: { meeting_id: MEETING.id, state: 'recording', started_at: MEETING.started_at, elapsed_s: 872, tracks: ['me', 'others'], warnings: [] }
    })
    render(<RecordScreen api={api} />)
    expect(await screen.findByRole('heading', { level: 1, name: /Budget check-in/ })).toBeInTheDocument()
    expect(screen.getByLabelText('Notes')).toHaveValue('Q4 spend')
    expect(api.startRecording).not.toHaveBeenCalled()
  })

  it('shows a recording that is already stopping as Saving audio', async () => {
    const api = stubApi({
      current: { meeting_id: MEETING.id, state: 'stopping', started_at: MEETING.started_at, elapsed_s: 872, tracks: ['me', 'others'], warnings: [] }
    })
    render(<RecordScreen api={api} />)
    expect(await screen.findByText('Saving audio')).toBeInTheDocument()
    expect(screen.getByRole('timer')).toHaveTextContent('00:14:32')
  })

  it('goes back to the ready screen and says the audio is saved after recording.stopped', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(api.stopRecording).toHaveBeenCalledTimes(1)
    expect(await screen.findByText('Saving audio')).toBeInTheDocument()
    api.emit({ type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason: 'user', job_id: 'job_1' } })
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Your audio is saved. Tala is transcribing it now.'))
  })

  it('shows the stopping screen when the backend stops the recording itself (disk full)', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    act(() => api.emit({ type: 'recording.stopping', data: { meeting_id: MEETING.id, reason: 'disk_full' } }))
    expect(await screen.findByText('Saving audio')).toBeInTheDocument()
  })
})

describe('what happens when the backend is not there', () => {
  it('shows "Tala isn\'t responding" and keeps Start recording off when the first call fails', async () => {
    const api = stubApi()
    api.getDevices.mockRejectedValue(new TypeError('Failed to fetch'))
    render(<RecordScreen api={api} />)
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled()
  })

  it('Try again asks for the devices again and clears the alert when Tala answers', async () => {
    const api = stubApi()
    api.getDevices.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const user = userEvent.setup()
    render(<RecordScreen api={api} />)
    await screen.findByText("Tala isn't responding")
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await screen.findByText('Sound check')
    expect(screen.queryByText("Tala isn't responding")).not.toBeInTheDocument()
    expect(api.getDevices).toHaveBeenCalledTimes(2)
  })

  it('does not start a sound check while Tala is not answering', async () => {
    const api = stubApi()
    api.getDevices.mockRejectedValue(new TypeError('Failed to fetch'))
    render(<RecordScreen api={api} />)
    await screen.findByText("Tala isn't responding")
    expect(api.startSoundcheck).not.toHaveBeenCalled()
  })

  it('shows an alert, not a recording, when Start fails because the backend dropped', async () => {
    const api = stubApi()
    api.startRecording.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    expect(screen.queryByRole('timer')).not.toBeInTheDocument()
  })

  it('tells the user when Stop recording fails', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    api.stopRecording.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala couldn't stop the recording")
    expect(screen.queryByText("Tala couldn't start recording")).not.toBeInTheDocument()
  })
})

describe('device states', () => {
  it('keeps Start recording enabled with one track and says what will be recorded (no mic)', async () => {
    const api = stubApi({ devices: { ...OK_DEVICES, microphone: { state: 'not_found', name: null } } })
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeEnabled()
    expect(screen.getByText('Records computer audio only until a mic is found')).toBeInTheDocument()
    expect(screen.getByText("Tala can't find a microphone")).toBeInTheDocument()
  })

  it('refuses to start with a blocked microphone even though consent is ticked', async () => {
    const api = stubApi({ devices: { ...OK_DEVICES, microphone: { state: 'blocked', name: null } } })
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(api.startRecording).not.toHaveBeenCalled()
  })

  it('shows the backend message when no audio device exists at all', async () => {
    const api = stubApi({ devices: { microphone: { state: 'not_found', name: null }, computer_audio: { state: 'not_found', name: null } } })
    api.startRecording.mockRejectedValueOnce(apiError(409, 'NO_AUDIO_DEVICE', "Tala can't find a microphone or computer audio."))
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByText("Tala can't find a microphone or computer audio.")).toBeInTheDocument()
  })

  it('shows OUTPUT_FOLDER_UNAVAILABLE as a plain message', async () => {
    const api = stubApi()
    api.startRecording.mockRejectedValueOnce(apiError(409, 'OUTPUT_FOLDER_UNAVAILABLE', "Tala can't save to your meeting folder. Pick another folder in Settings.", { path: 'E:\\Meetings' }))
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala can't save to your meeting folder")
  })

  it('does not show a disk-full alert with an undefined number when the details are missing', async () => {
    const api = stubApi()
    api.startRecording.mockRejectedValueOnce(apiError(507, 'DISK_FULL', 'This PC is almost out of space.', {}))
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).not.toMatch(/undefined|NaN|null/)
  })
})

describe('the sound check', () => {
  it('starts on the ready screen, stops when a recording starts, and stops on leaving', async () => {
    const api = stubApi()
    const user = await ready(api)
    expect(api.startSoundcheck).toHaveBeenCalled()
    await startRecording(api, user)
    expect(api.stopSoundcheck).toHaveBeenCalled()
  })

  it('stops listening to events and the sound check when the screen closes', async () => {
    const api = stubApi()
    const { unmount } = render(<RecordScreen api={api} />)
    await waitFor(() => expect(api.startSoundcheck).toHaveBeenCalled())
    expect(api.listeners).toBe(1)
    unmount()
    expect(api.listeners).toBe(0)
    expect(api.stopSoundcheck).toHaveBeenCalled()
  })

  it('repeats POST /soundcheck about every 30 seconds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const api = stubApi()
      render(<RecordScreen api={api} />)
      await waitFor(() => expect(api.startSoundcheck).toHaveBeenCalled())
      const first = api.startSoundcheck.mock.calls.length
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000)
      })
      expect(api.startSoundcheck.mock.calls.length).toBe(first + 1)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('live notes', () => {
  it('saves notes typed during the meeting once, about a second after the last key', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const api = stubApi()
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      render(<RecordScreen api={api} />)
      await screen.findByRole('checkbox', CONSENT)
      await startRecording(api, user)
      await user.type(screen.getByLabelText('Notes'), 'Decision: hold')
      expect(api.patchMeeting).not.toHaveBeenCalled()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1100)
      })
      expect(api.patchMeeting).toHaveBeenCalledTimes(1)
      expect(api.patchMeeting).toHaveBeenCalledWith(MEETING.id, { notes: 'Decision: hold' })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('wording', () => {
  it.each(['ready', 'recording'] as const)('never says "minutes" (%s)', async (kind) => {
    const api = stubApi(
      kind === 'recording'
        ? { current: { meeting_id: MEETING.id, state: 'recording', started_at: MEETING.started_at, elapsed_s: 5, tracks: ['me', 'others'], warnings: [] } }
        : {}
    )
    const { container } = render(<RecordScreen api={api} />)
    await screen.findAllByText(/Your mic/)
    expect(container.textContent).not.toMatch(/\bminutes\b/i)
  })

  it('keeps a started response with a warning from hiding the timer', async () => {
    const api = stubApi()
    api.startRecording.mockResolvedValueOnce(started([{ code: 'MIC_SILENT', message: 'Your mic is silent.' }]))
    const user = await ready(api)
    await user.click(screen.getByRole('checkbox', CONSENT))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByRole('timer')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Your mic is silent')
  })
})

describe('stop and notes edge cases', () => {
  it('shows "Tala couldn\'t stop the recording" on the recording view, and never on the ready screen', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    api.stopRecording.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByText("Tala couldn't stop the recording")).toBeInTheDocument()
    expect(screen.getByRole('timer')).toBeInTheDocument()
    // The recording ends some other way: the ready screen must not show the old stop error.
    api.emit({ type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason: 'user', job_id: null } })
    expect(await screen.findByRole('checkbox', CONSENT)).toBeInTheDocument()
    expect(screen.queryByText("Tala couldn't stop the recording")).not.toBeInTheDocument()
  })

  it('saves notes typed while it says Saving audio', async () => {
    const api = stubApi()
    const user = await ready(api)
    await startRecording(api, user)
    act(() => api.emit({ type: 'recording.stopping', data: { meeting_id: MEETING.id, reason: 'user' } }))
    await screen.findByText('Saving audio')
    await user.type(screen.getByLabelText('Notes'), ' late')
    act(() => api.emit({ type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason: 'user', job_id: null } }))
    await waitFor(() => expect(api.patchMeeting).toHaveBeenCalledWith(MEETING.id, { notes: expect.stringContaining('late') }))
  })

  it('does not request a summary or send anything but the recording fields', async () => {
    const api = stubApi()
    const user = await ready(api)
    await user.type(screen.getByLabelText('Title'), 'Weekly')
    await startRecording(api, user)
    expect(Object.keys(api.startRecording.mock.calls[0][0]).sort()).toEqual(['attendees', 'consent_confirmed', 'notes', 'title'])
  })
})
