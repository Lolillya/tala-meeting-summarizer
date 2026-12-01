import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { launch, SHOTS, type Launched } from './helpers'

mkdirSync(SHOTS, { recursive: true })
let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

// Each scenario with the design frame it is compared with (docs/designs/<theme>/<file>.png).
const FRAMES = [
  ['settings', 'settings', 'Changes save as soon as you make them.'],
  ['settings-needs-api-key', 'settings-needs-api-key', /Summaries are paused: Budget check-in is waiting/],
  ['first-run-welcome', 'first-run-welcome', 'Welcome to Tala'],
  ['first-run-about-you', 'first-run-about-you', 'About you'],
  ['first-run-check-setup', 'first-run-check-setup', 'Whisper small is installed and ready'],
  ['first-run-check-setup-downloading', 'first-run-check-setup-downloading', 'Downloading Whisper small · 45% of 484 MB']
] as const

// States the designs don't have, checked for the same things.
const EXTRA = [
  ['settings-save-failed', 'Changes save as soon as you make them.'],
  ['settings-offline', "Tala isn't responding"],
  ['first-run-download-failed', 'Check your setup'],
  ['first-run-needs-attention', 'Windows is blocking your microphone'],
  ['first-run-offline', "Tala isn't responding"]
] as const

const SIZES: [number, number][] = [
  [1280, 800],
  [960, 600]
]

/** Every control that can be pressed or typed into, with its height; anything under 32 px is returned. */
const smallTargets = (page: Page): Promise<string[]> =>
  page.evaluate(() => {
    const out: string[] = []
    for (const el of document.querySelectorAll<HTMLElement>('button, input, textarea, [role=radio], [role=combobox], a')) {
      const r = el.getBoundingClientRect()
      if (r.width === 0 || el.classList.contains('sr-only')) continue
      const name = (el.getAttribute('aria-label') ?? el.textContent ?? el.getAttribute('id') ?? el.tagName).trim().slice(0, 30)
      if (!name && el.tagName === 'BUTTON') out.push('unnamed button')
      if (r.height < 31.5 || r.width < 31.5) out.push(`${name}: ${r.width}x${r.height}`)
    }
    return out
  })

async function check(page: Page, errors: string[]): Promise<void> {
  expect(await smallTargets(page)).toEqual([])
  const body = await page.evaluate(() => ({
    text: document.body.innerText,
    overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    unnamedBars: [...document.querySelectorAll('[role=progressbar]')].filter((e) => !e.getAttribute('aria-label')).length
  }))
  expect(body.text).not.toMatch(/\bminutes\b/i)
  expect(body.overflow).toBeLessThanOrEqual(0)
  expect(body.unnamedBars).toBe(0)
  expect(errors).toEqual([])
}

for (const [scenario, file, text] of FRAMES) {
  for (const theme of ['light', 'dark'] as const) {
    for (const [w, h] of SIZES) {
      test(`${scenario} · ${theme} · ${w}x${h}`, async () => {
        t = await launch(scenario, theme, [w, h])
        await expect(t.page.getByText(text).first()).toBeVisible()
        await t.page.waitForTimeout(250)
        await check(t.page, t.errors)
        await t.page.screenshot({ path: join(SHOTS, `${file}-${theme}-${w}x${h}.png`) })
      })
    }
  }
}

for (const [scenario, text] of EXTRA) {
  test(`${scenario}: shows its state, targets are 32 px, no "minutes"`, async () => {
    t = await launch(scenario, 'light', [960, 600])
    await expect(t.page.getByText(text).first()).toBeVisible()
    await check(t.page, t.errors)
    await t.page.screenshot({ path: join(SHOTS, `${scenario}-light-960x600.png`) })
  })
}

test.describe('Settings', () => {
  test('keyboard: edit the name and save with Tab, change the theme with the arrow keys', async () => {
    t = await launch('settings')
    const name = t.page.getByLabel('Your name')
    await name.focus()
    await t.page.keyboard.press('End')
    await t.page.keyboard.type('!')
    await t.page.keyboard.press('Tab')
    await expect(t.page.getByRole('status').filter({ hasText: 'Saved' })).toHaveCount(1)
    // The focus ring is drawn.
    await t.page.getByRole('radio', { name: 'Light' }).focus()
    expect(await t.page.getByRole('radio', { name: 'Light' }).evaluate((el) => getComputedStyle(el).outlineStyle)).not.toBe('none')
    await t.page.keyboard.press('ArrowRight')
    await t.page.keyboard.press('Space')
    await expect(t.page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await expect(t.page.getByRole('radio', { name: 'Dark' })).toBeChecked()
  })

  test('the theme switch applies at once, and Match Windows follows Windows', async () => {
    t = await launch('settings', 'light')
    await t.page.getByRole('radio', { name: 'Dark' }).click()
    await expect(t.page.locator('html')).toHaveAttribute('data-theme', 'dark')
    expect(await t.page.evaluate(() => localStorage.getItem('tala-theme'))).toBe('dark')
    await t.page.getByRole('radio', { name: 'Light' }).click()
    await expect(t.page.locator('html')).toHaveAttribute('data-theme', 'light')
    await t.page.getByRole('radio', { name: 'Match Windows' }).click()
    const windows = await t.page.evaluate(() => (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'))
    await expect(t.page.locator('html')).toHaveAttribute('data-theme', windows)
  })

  test('a failed save keeps what was typed and says why', async () => {
    t = await launch('settings-save-failed')
    const name = t.page.getByLabel('Your name')
    await name.fill('Ana')
    await name.press('Enter')
    await expect(t.page.getByRole('alert')).toContainText("Another program has Tala's settings file open")
    await expect(name).toHaveValue('Ana')
  })

  test('the API key is never asked for, shown or stored', async () => {
    t = await launch('settings-needs-api-key')
    await t.page.getByRole('button', { name: 'How to set it' }).click()
    await expect(t.page.getByText('Edit environment variables for your account')).toBeVisible()
    expect(await t.page.getByRole('textbox').count()).toBe(2)
    const html = await t.page.content()
    expect(html).not.toMatch(/sk-ant/i)
    const stored = await t.page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))
    expect(stored).not.toMatch(/sk-ant|api[_-]?key/i)
  })

  test('the sidebar marks Settings as the open page, in the rail too', async () => {
    t = await launch('settings', 'light', [960, 600])
    await expect(t.page.getByRole('navigation').getByRole('button', { name: 'Settings' })).toHaveAttribute('aria-current', 'page')
    expect(await t.page.evaluate(() => document.querySelector('nav')?.getBoundingClientRect().width)).toBe(56)
  })
})

test.describe('Open settings reaches Settings', () => {
  test('from Record (disk full)', async () => {
    t = await launch('disk-full')
    // The start is refused, then the alert offers Tala's own Settings (the output folder).
    await t.page.getByRole('checkbox', { name: "I've told everyone in the meeting that it's being recorded" }).check()
    await t.page.getByRole('button', { name: 'Start recording' }).click()
    await t.page.getByRole('button', { name: 'Open settings' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
    await expect(t.page.getByLabel('Folder')).toBeVisible()
  })

  test('from Processing (no speech)', async () => {
    t = await launch('processing-failed-no-speech')
    await t.page.getByRole('button', { name: 'Open settings' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
    await expect(t.page.getByRole('combobox', { name: 'Language' })).toBeVisible()
  })

  test('from the Meeting screen (summary failed)', async () => {
    t = await launch('meeting-summary-failed')
    await t.page.getByRole('button', { name: 'Settings', exact: true }).last().click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
  })

  test('from the sidebar, and back to Record from it', async () => {
    t = await launch('ready')
    await t.page.getByRole('navigation').getByRole('button', { name: 'Settings' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
    await t.page.getByRole('navigation').getByRole('button', { name: 'New recording' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
  })
})

test.describe('First run', () => {
  const openApp = (page: Page, app: Launched['app'], query: Record<string, string>): Promise<void> =>
    app
      .evaluate(
        async ({ BrowserWindow }, { query }) => {
          const win = BrowserWindow.getAllWindows()[0]
          const url = new URL(win.webContents.getURL())
          await win.loadURL(url.protocol + '//' + url.host + url.pathname + '?' + new URLSearchParams(query))
        },
        { query }
      )
      .then(() => page.waitForSelector('#root > *'))

  test('welcome to the app: Get started, Continue, Finish setup, then the Record screen, with no sidebar before it', async () => {
    t = await launch('first-run-welcome')
    await expect(t.page.getByRole('navigation')).toHaveCount(0)
    await t.page.getByRole('button', { name: 'Get started' }).click()
    await expect(t.page.getByRole('heading', { name: 'About you' })).toBeFocused()
    await t.page.getByRole('button', { name: 'Continue' }).click()
    await expect(t.page.getByRole('heading', { name: 'Check your setup' })).toBeVisible()
    await t.page.getByRole('button', { name: 'Finish setup' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
    await expect(t.page.getByRole('navigation')).toBeVisible()
    expect(await t.page.evaluate(() => localStorage.getItem('tala-first-run-done'))).toBe('1')
    expect(t.errors).toEqual([])
  })

  test('shows on a first launch, and never again once finished', async () => {
    t = await launch('first-run-welcome')
    await t.page.evaluate(() => localStorage.removeItem('tala-first-run-done'))
    // A real launch has no ?scenario=.
    await openApp(t.page, t.app, { theme: 'light' })
    await expect(t.page.getByRole('heading', { name: 'Welcome to Tala' })).toBeVisible()
    await t.page.getByRole('button', { name: 'Get started' }).click()
    await t.page.getByRole('button', { name: 'Continue' }).click()
    await t.page.getByRole('button', { name: 'Finish setup' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
    await openApp(t.page, t.app, { theme: 'light' })
    await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
    await expect(t.page.getByText('Welcome to Tala')).toHaveCount(0)
    await t.page.evaluate(() => localStorage.removeItem('tala-first-run-done'))
  })

  test('keyboard: the whole flow works with Tab and Enter', async () => {
    t = await launch('first-run-welcome')
    await t.page.getByRole('button', { name: 'Get started' }).focus()
    await t.page.keyboard.press('Enter')
    await expect(t.page.getByLabel('Your name')).toBeVisible()
    await t.page.getByLabel('Your name').focus()
    await t.page.keyboard.press('Enter') // submits the form: Continue
    await expect(t.page.getByRole('heading', { name: 'Check your setup' })).toBeVisible()
    await t.page.getByRole('button', { name: 'Finish setup' }).focus()
    expect(await t.page.getByRole('button', { name: 'Finish setup' }).evaluate((el) => getComputedStyle(el).outlineStyle)).not.toBe('none')
    await t.page.keyboard.press('Enter')
    await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
  })

  test('the download moves to ready while setup stays finishable', async () => {
    t = await launch('first-run-download')
    await expect(t.page.getByText(/Downloading Whisper small · \d+% of 484 MB/)).toBeVisible()
    await expect(t.page.getByRole('button', { name: 'Finish setup' })).toBeEnabled()
    await expect(t.page.getByText('Whisper small is installed and ready', { exact: true })).toBeVisible({ timeout: 15_000 })
  })

  test('a failed download says why and Try again starts it again', async () => {
    t = await launch('first-run-download-failed')
    await expect(t.page.getByText("Tala couldn't download the Whisper model.").first()).toBeVisible({ timeout: 10_000 })
    await t.page.getByRole('button', { name: 'Try again' }).click()
    await expect(t.page.getByText(/Downloading Whisper small/)).toBeVisible()
  })
})
