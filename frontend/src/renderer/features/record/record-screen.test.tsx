import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeApi, type FakeTalaApi, type Scenario } from '@api'
import { RecordScreen } from './record-screen'

let api: FakeTalaApi

function setup(scenario: Scenario) {
  api = createFakeApi(scenario)
  const spy = vi.spyOn(api, 'startRecording')
  render(<RecordScreen api={api} />)
  return { spy, user: userEvent.setup() }
}

const consentBox = (): Promise<HTMLElement> => screen.findByRole('checkbox', { name: /told everyone in the meeting/ })

afterEach(() => api.dispose())

describe('Record screen', () => {
  it('keeps Start recording off until the consent box is ticked', async () => {
    const { spy, user } = setup('ready')
    const start = await screen.findByRole('button', { name: 'Start recording' })
    expect(start).toBeDisabled()
    expect(screen.getByText('Tick the consent box to start')).toBeInTheDocument()
    await user.click(start)
    expect(spy).not.toHaveBeenCalled()

    await user.click(await consentBox())
    expect(start).toBeEnabled()
  })

  it('starts with consent_confirmed true, then shows the timer and a Recording status', async () => {
    const { spy, user } = setup('ready')
    await user.type(await screen.findByLabelText('Title'), 'Budget check-in')
    await user.click(await consentBox())
    await user.click(screen.getByRole('button', { name: 'Start recording' }))

    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ title: 'Budget check-in', consent_confirmed: true }))
    expect(await screen.findByRole('heading', { name: 'Budget check-in' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Recording')
    expect(screen.getByRole('timer')).toHaveTextContent(/^\d{2}:\d{2}:\d{2}$/)
    expect(screen.getByText(/Consent confirmed at \d{2}:\d{2}/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stop recording' })).toBeEnabled()
  })

  it('shows Saving audio after Stop', async () => {
    const { user } = setup('recording')
    await user.click(await screen.findByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByText('Saving audio')).toBeInTheDocument()
    expect(screen.getByText('Stopped')).toBeInTheDocument()
  })

  it('explains a blocked microphone and keeps recording off', async () => {
    const { user } = setup('mic-blocked')
    await user.click(await consentBox())
    expect(await screen.findByText('Windows is blocking your microphone')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled()
    expect(screen.getByText('Blocked by Windows')).toBeInTheDocument()
  })

  it('shows the disk-full alert after a refused start', async () => {
    const { user } = setup('disk-full')
    await user.click(await consentBox())
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByText('This PC is almost out of space')).toBeInTheDocument()
    expect(screen.getByText(/this drive has 1\.2 GB left/)).toBeInTheDocument()
    expect(screen.getByText('Needs 2 GB free on this drive')).toBeInTheDocument()
  })

  it('warns when the mic is silent during a recording', async () => {
    setup('mic-silent')
    expect(await screen.findByText('Your mic is silent')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open sound settings' })).toBeInTheDocument()
    expect(screen.getByText('No sound')).toBeInTheDocument()
  })

  it('offers Try again when a device is missing', async () => {
    setup('no-computer-audio')
    expect(await screen.findByText("Tala can't hear your computer audio")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(screen.getByText('Not found')).toBeInTheDocument()
  })

  it('says so when the backend does not answer', async () => {
    setup('offline')
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
  })
})
