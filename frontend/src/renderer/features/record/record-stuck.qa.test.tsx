import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MEETING, stubApi } from '@/test/stub-api'
import { RecordScreen } from './record-screen'

const CONSENT = { name: /told everyone in the meeting/ }
const stoppedEvent = { type: 'recording.stopped', data: { meeting_id: MEETING.id, duration_s: 10, reason: 'user', job_id: 'job_1' } } as const

async function recording() {
  const api = stubApi()
  const user = userEvent.setup()
  render(<RecordScreen api={api} />)
  await user.click(await screen.findByRole('checkbox', CONSENT))
  await user.click(screen.getByRole('button', { name: 'Start recording' }))
  await screen.findByRole('timer')
  return { api, user }
}

async function stuck() {
  const { api, user } = await recording()
  await user.type(screen.getByLabelText('Notes'), ' keep me')
  api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
  act(() => api.emit(stoppedEvent))
  await screen.findByText("Tala couldn't save your notes")
  return { api, user }
}

describe('a stop that gets stuck on the notes save', () => {
  it('says the audio is saved: badge, hint and plain wording', async () => {
    await stuck()
    expect(screen.getAllByText('Audio saved').length).toBeGreaterThan(0)
    expect(screen.queryByText('Saving audio')).not.toBeInTheDocument()
    expect(screen.getByText('Both tracks are saved on this PC')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Your audio is saved, and your notes are still here.')
    expect(screen.getByRole('alert').textContent).not.toMatch(/minutes|undefined/i)
  })

  it('offers Try again, Copy notes and Continue without saving', async () => {
    await stuck()
    for (const name of ['Try again', 'Copy notes', 'Continue without saving']) expect(screen.getByRole('button', { name })).toBeEnabled()
  })

  it('Copy notes puts the notes on the clipboard and says Copied', async () => {
    const { user } = await stuck()
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    await user.click(screen.getByRole('button', { name: 'Copy notes' }))
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('keep me'))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('Continue without saving returns to Ready, and a new recording can start only with consent', async () => {
    const { api, user } = await stuck()
    await user.click(screen.getByRole('button', { name: 'Continue without saving' }))
    const consent = await screen.findByRole('checkbox', CONSENT)
    expect(consent).not.toBeChecked()
    expect(screen.queryByText("Tala couldn't save your notes")).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled()
    // A real backend gives every recording its own id (the screen ignores a late start for a meeting that already stopped).
    api.startRecording.mockResolvedValueOnce({ meeting_id: 'mtg_00000000000000000000000000000002', started_at: new Date().toISOString(), consent_confirmed_at: new Date().toISOString(), tracks: ['me', 'others'], warnings: [] })
    await user.click(consent)
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByRole('timer')).toBeInTheDocument()
    expect(api.startRecording).toHaveBeenCalledTimes(2)
  })

  it('Continue without saving is not offered before the audio is saved', async () => {
    const { api, user } = await recording()
    await user.type(screen.getByLabelText('Notes'), ' x')
    api.patchMeeting.mockRejectedValue(new TypeError('Failed to fetch'))
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(screen.queryByRole('button', { name: 'Continue without saving' })).not.toBeInTheDocument()
  })

  it('a recording.stopping with the v1.1 reason "error" shows Saving audio', async () => {
    const { api } = await recording()
    act(() => api.emit({ type: 'recording.stopping', data: { meeting_id: MEETING.id, reason: 'error' } }))
    expect(await screen.findByText('Saving audio')).toBeInTheDocument()
  })
})
