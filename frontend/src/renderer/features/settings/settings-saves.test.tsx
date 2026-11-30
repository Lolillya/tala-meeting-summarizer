import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeSettingsApi, type FakeSettingsApi } from '@api'
import { SettingsScreen } from './settings-screen'

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.setPointerCapture = () => undefined
  Element.prototype.releasePointerCapture = () => undefined
  Element.prototype.scrollIntoView = () => undefined
})

let api: FakeSettingsApi
type Patch = Parameters<FakeSettingsApi['patchSettings']>[0]

/** Every PATCH waits until the test lets it through, so the order and the timing are the test's. */
function hold() {
  const real = api.patchSettings.bind(api)
  const pending: { patch: Patch; release: () => void }[] = []
  vi.spyOn(api, 'patchSettings').mockImplementation(
    (patch) =>
      new Promise((resolve, reject) => {
        pending.push({ patch, release: () => void real(patch).then(resolve, reject) })
      })
  )
  return pending
}

async function setup() {
  api = createFakeSettingsApi('settings')
  render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
  return { user: userEvent.setup(), name: await screen.findByLabelText('Your name') }
}

afterEach(() => api.dispose())

describe('Settings: saves that are still on their way', () => {
  it('Enter and then Tab send one PATCH, not two', async () => {
    const { user, name } = await setup()
    const pending = hold()
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    await user.tab()
    expect(pending).toHaveLength(1)
    await act(async () => pending[0].release())
    expect(await screen.findByRole('status')).toHaveTextContent('Saved')
    expect(pending).toHaveLength(1)
  })

  it('what is typed while a save is on its way stays, and is saved next', async () => {
    const { user, name } = await setup()
    const pending = hold()
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    await user.type(name, 'X')
    await act(async () => pending[0].release())
    expect(name).toHaveValue('AnaX')
    await user.tab()
    expect(pending).toHaveLength(2)
    expect(pending[1].patch).toEqual({ your_name: 'AnaX' })
    await act(async () => pending[1].release())
    await waitFor(() => expect(name).toHaveValue('AnaX'))
    expect(await api.getSettings()).toMatchObject({ your_name: 'AnaX' })
  })

  it('two changes go one after the other, so a slow reply cannot put the old name back', async () => {
    const { user, name } = await setup()
    const pending = hold()
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    await user.click(screen.getByRole('combobox', { name: 'Language' }))
    await user.click(await screen.findByRole('option', { name: 'English' }))
    // The language waits for the name: only one PATCH is out.
    expect(pending).toHaveLength(1)
    expect(pending[0].patch).toEqual({ your_name: 'Ana' })
    await act(async () => pending[0].release())
    await waitFor(() => expect(pending).toHaveLength(2))
    await act(async () => pending[1].release())
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Language' })).toHaveTextContent('English'))
    expect(name).toHaveValue('Ana')
    expect(await api.getSettings()).toMatchObject({ your_name: 'Ana', language: 'en' })
  })

  it('Ana, then Bo, then Ana again ends on Ana, not on Bo', async () => {
    const { user, name } = await setup()
    const pending = hold()
    for (const text of ['Ana', 'Bo', 'Ana']) {
      await user.clear(name)
      await user.type(name, `${text}{Enter}`)
    }
    // One save at a time: Ana is out, Bo and the second Ana wait their turn.
    expect(pending).toHaveLength(1)
    await act(async () => pending[0].release())
    await waitFor(() => expect(pending).toHaveLength(2))
    expect(pending[1].patch).toEqual({ your_name: 'Bo' })
    await act(async () => pending[1].release())
    await waitFor(() => expect(pending).toHaveLength(3))
    expect(pending[2].patch).toEqual({ your_name: 'Ana' })
    await act(async () => pending[2].release())
    await waitFor(() => expect(name).toHaveValue('Ana'))
    expect(await api.getSettings()).toMatchObject({ your_name: 'Ana' })
  })

  it('typing the old saved value back while a save is on its way saves it, so the old value wins again', async () => {
    const { user, name } = await setup()
    const pending = hold()
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    await user.clear(name)
    await user.type(name, 'Maria Santos')
    await user.tab()
    expect(pending).toHaveLength(1)
    await act(async () => pending[0].release())
    await waitFor(() => expect(pending).toHaveLength(2))
    expect(pending[1].patch).toEqual({ your_name: 'Maria Santos' })
    await act(async () => pending[1].release())
    await waitFor(() => expect(name).toHaveValue('Maria Santos'))
    expect(await api.getSettings()).toMatchObject({ your_name: 'Maria Santos' })
  })

  it('a save that failed is sent again when the user commits the same text again', async () => {
    api = createFakeSettingsApi('settings-save-failed')
    render(<SettingsScreen api={api} theme="light" onThemeChange={vi.fn()} />)
    const user = userEvent.setup()
    const name = await screen.findByLabelText('Your name')
    const patch = vi.spyOn(api, 'patchSettings')
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    await screen.findByRole('alert')
    await user.type(name, '{Enter}')
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2))
    expect(name).toHaveValue('Ana')
  })
})
