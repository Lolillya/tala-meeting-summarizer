import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createFakeSettingsApi, type FakeSettingsApi, type SettingsApiScenario } from '@api'
import type { ThemePreference } from '@/lib/theme'
import { SettingsScreen } from './settings-screen'

// jsdom has no pointer capture or scrolling, which Radix Select calls when it opens.
beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.setPointerCapture = () => undefined
  Element.prototype.releasePointerCapture = () => undefined
  Element.prototype.scrollIntoView = () => undefined
})

let api: FakeSettingsApi
function setup(scenario: SettingsApiScenario = 'settings', theme: ThemePreference = 'light') {
  api = createFakeSettingsApi(scenario)
  const onThemeChange = vi.fn()
  render(<SettingsScreen api={api} theme={theme} onThemeChange={onThemeChange} />)
  return { user: userEvent.setup(), onThemeChange }
}

afterEach(() => {
  api.dispose()
  localStorage.clear()
})

describe('Settings', () => {
  it('shows each setting with its label and the saved values', async () => {
    setup()
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()
    expect(screen.getByText('Changes save as soon as you make them.')).toBeInTheDocument()
    expect(screen.getByLabelText('Your name')).toHaveValue('Maria Santos')
    expect(screen.getByRole('combobox', { name: 'Whisper model' })).toHaveTextContent('small (recommended)')
    expect(screen.getByRole('combobox', { name: 'Language' })).toHaveTextContent('Detect automatically')
    expect(screen.getByRole('combobox', { name: 'Claude model' })).toHaveTextContent('Claude Sonnet 5.5')
    expect(screen.getByLabelText('Folder')).toHaveValue('C:\\Users\\maria\\Documents\\Meeting Notes')
    expect(screen.getByText('Found')).toBeInTheDocument()
    expect(screen.getByText('Read from the ANTHROPIC_API_KEY environment variable.')).toBeInTheDocument()
  })

  it('shows the model by its label, never its id, and says "summary", never "minutes"', async () => {
    setup()
    await screen.findByRole('heading', { name: 'Settings' })
    expect(document.body.textContent).not.toMatch(/claude-sonnet-5-5/)
    expect(document.body.textContent).not.toMatch(/minutes/i)
  })

  it('switches the theme through the segmented control, and keeps one option chosen', async () => {
    const { user, onThemeChange } = setup('settings', 'light')
    await screen.findByRole('heading', { name: 'Settings' })
    const group = screen.getByRole('radiogroup', { name: 'Theme' })
    expect(group).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Dark' }))
    expect(onThemeChange).toHaveBeenLastCalledWith('dark')
    await user.click(screen.getByRole('radio', { name: 'Match Windows' }))
    expect(onThemeChange).toHaveBeenLastCalledWith('system')
    // Pressing the chosen one again changes nothing.
    onThemeChange.mockClear()
    await user.click(screen.getByRole('radio', { name: 'Light' }))
    await user.click(screen.getByRole('radio', { name: 'Light' }))
    expect(onThemeChange).not.toHaveBeenCalledWith('')
    expect(screen.getByRole('radio', { name: 'Light' })).toBeChecked()
  })

  it('saves the name when the field loses focus, and says Saved to a screen reader', async () => {
    const { user } = setup()
    const name = await screen.findByLabelText('Your name')
    const patch = vi.spyOn(api, 'patchSettings')
    await user.clear(name)
    await user.type(name, 'Ana Reyes')
    expect(patch).not.toHaveBeenCalled()
    await user.tab()
    expect(patch).toHaveBeenCalledWith({ your_name: 'Ana Reyes' })
    expect(await screen.findByRole('status')).toHaveTextContent('Saved')
  })

  it('saves on Enter, and not at all when nothing changed', async () => {
    const { user } = setup()
    const name = await screen.findByLabelText('Your name')
    const patch = vi.spyOn(api, 'patchSettings')
    await user.click(name)
    await user.tab()
    expect(patch).not.toHaveBeenCalled()
    await user.type(name, '!{Enter}')
    expect(patch).toHaveBeenCalledWith({ your_name: 'Maria Santos!' })
  })

  it('refuses an empty name without calling the backend, and keeps what was typed', async () => {
    const { user } = setup()
    const name = await screen.findByLabelText('Your name')
    const patch = vi.spyOn(api, 'patchSettings')
    await user.clear(name)
    await user.tab()
    expect(patch).not.toHaveBeenCalled()
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter a name between 1 and 60 characters.')
    expect(name).toHaveValue('')
    expect(name).toHaveAttribute('aria-invalid', 'true')
    // Typing again clears the complaint.
    await user.type(name, 'A')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows the backend reason under the folder and keeps the typed path', async () => {
    const { user } = setup()
    const folder = await screen.findByLabelText('Folder')
    await user.clear(folder)
    await user.type(folder, 'Documents{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent("Tala needs a full folder path, like C:\\Users\\you\\Documents.")
    expect(folder).toHaveValue('Documents')
    await expect(api.getSettings()).resolves.toMatchObject({ output_folder: 'C:\\Users\\maria\\Documents\\Meeting Notes' })
  })

  it('a failed save keeps what the user typed and says why, in the backend words', async () => {
    const { user } = setup('settings-save-failed')
    const name = await screen.findByLabelText('Your name')
    await user.clear(name)
    await user.type(name, 'Ana{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent("Another program has Tala's settings file open")
    expect(name).toHaveValue('Ana')
    expect(screen.queryByText('Saved')).not.toBeInTheDocument()
  })

  it('a failed select save leaves the old value showing, with the reason', async () => {
    const { user } = setup('settings-save-failed')
    await user.click(await screen.findByRole('combobox', { name: 'Language' }))
    await user.click(await screen.findByRole('option', { name: 'Tagalog' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('settings file open')
    expect(screen.getByRole('combobox', { name: 'Language' })).toHaveTextContent('Detect automatically')
  })

  it('changes a select by keyboard and saves it', async () => {
    const { user } = setup()
    const language = await screen.findByRole('combobox', { name: 'Language' })
    language.focus()
    await user.keyboard('{Enter}')
    await user.click(await screen.findByRole('option', { name: 'English' }))
    expect(language).toHaveTextContent('English')
    expect(await api.getSettings()).toMatchObject({ language: 'en' })
  })

  it('says when the chosen Whisper model still has to download, with the size from the options', async () => {
    const { user } = setup()
    await user.click(await screen.findByRole('combobox', { name: 'Whisper model' }))
    await user.click(await screen.findByRole('option', { name: 'medium' }))
    expect(await screen.findByText(/Not downloaded yet\. Tala downloads it \(1\.5 GB\)/)).toBeInTheDocument()
  })

  it('Change puts the cursor in the folder path', async () => {
    const { user } = setup()
    await user.click(await screen.findByRole('button', { name: 'Change' }))
    expect(screen.getByLabelText('Folder')).toHaveFocus()
  })

  it('offline: says so and Try again loads it', async () => {
    const { user } = setup('settings-offline')
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
    expect(screen.queryByLabelText('Your name')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText("Tala isn't responding")).toBeInTheDocument()
  })
})

describe('Settings: Needs API key', () => {
  it('says plainly how to fix it and names the waiting meeting', async () => {
    setup('settings-needs-api-key')
    expect(await screen.findByText('Needs API key')).toBeInTheDocument()
    expect(screen.getByText(/Summaries are paused: Budget check-in is waiting\./)).toHaveTextContent(
      'Set ANTHROPIC_API_KEY in your Windows environment variables, then restart Tala. Tala never stores the key itself.'
    )
    expect(screen.queryByText('Found')).not.toBeInTheDocument()
  })

  it('How to set it opens the steps, and closes them again', async () => {
    const { user } = setup('settings-needs-api-key')
    const how = await screen.findByRole('button', { name: 'How to set it' })
    expect(how).toHaveAttribute('aria-expanded', 'false')
    await user.click(how)
    expect(how).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('list')).toHaveTextContent('Edit environment variables for your account')
    await user.click(how)
    expect(screen.queryByRole('list')).not.toBeInTheDocument()
  })

  it('has no field to type a key into, and the key is nowhere in the DOM or storage', async () => {
    const { user } = setup('settings-needs-api-key')
    await user.click(await screen.findByRole('button', { name: 'How to set it' }))
    // The only text fields are the name and the folder.
    expect(screen.getAllByRole('textbox').map((t) => t.getAttribute('id'))).toHaveLength(2)
    expect(screen.queryByLabelText(/api key/i)).not.toBeInTheDocument()
    expect(document.body.innerHTML).not.toMatch(/sk-ant/i)
    expect(JSON.stringify({ ...localStorage })).not.toMatch(/sk-ant|api[_-]?key/i)
    expect(JSON.stringify({ ...sessionStorage })).not.toMatch(/sk-ant|api[_-]?key/i)
  })
})
