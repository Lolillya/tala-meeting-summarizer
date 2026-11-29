import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { launch, SHOTS, type Launched } from './helpers'

mkdirSync(SHOTS, { recursive: true })
let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

const SCENARIOS = ['ready', 'recording', 'stopping', 'mic-silent', 'no-computer-audio', 'no-microphone', 'disk-full', 'mic-blocked', 'offline']
const CONSENT = /I've told everyone/

test.describe('real window', () => {
  test('opens with the title Tala and the 960 x 600 minimum', async () => {
    t = await launch('ready')
    expect(await t.page.title()).toBe('Tala')
    const win = await t.app.evaluate(({ BrowserWindow }) => {
      const w = BrowserWindow.getAllWindows()[0]
      return { content: w.getContentSize(), title: w.getTitle(), full: w.getMinimumSize() }
    })
    // useContentSize: the minimum is the content area, so shrinking the window can't go below it.
    await t.app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(300, 300))
    const shrunk = await t.app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].getContentSize())
    // Electron on Windows rounds the content minimum up by 1 px at 125% scaling (961 x 601).
    expect(shrunk[0]).toBeGreaterThanOrEqual(960)
    expect(shrunk[0]).toBeLessThanOrEqual(962)
    expect(shrunk[1]).toBeGreaterThanOrEqual(600)
    expect(shrunk[1]).toBeLessThanOrEqual(602)
    expect(win.full[0]).toBeGreaterThanOrEqual(960)
    expect(win.title).toBe('Tala')
    expect(t.errors).toEqual([])
  })

  for (const s of SCENARIOS) {
    test(`no console errors or CSP violations: ${s}`, async () => {
      t = await launch(s)
      await expect(t.page.getByRole('heading', { level: 1 })).toBeVisible()
      expect(t.errors).toEqual([])
    })
  }

  test('theme reaches the native window: dark', async () => {
    t = await launch('ready', 'dark')
    expect(await t.app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).toBe('dark')
    expect(await t.page.locator('html').getAttribute('data-theme')).toBe('dark')
  })

  test('Match Windows follows the system theme, and keeps following it', async () => {
    t = await launch('ready', 'system')
    expect(await t.app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).toBe('system')
    // Playwright forces prefers-color-scheme: light, so drive the system value by hand.
    await t.page.emulateMedia({ colorScheme: 'dark' })
    await expect(t.page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await t.page.emulateMedia({ colorScheme: 'light' })
    await expect(t.page.locator('html')).toHaveAttribute('data-theme', 'light')
  })

  test('Open settings (mic blocked) opens only the microphone privacy page', async () => {
    t = await launch('mic-blocked')
    await t.app.evaluate(({ shell }) => {
      const g = globalThis as unknown as { opened: string[] }
      g.opened = []
      shell.openExternal = async (u: string) => void g.opened.push(u)
    })
    await t.page.getByRole('checkbox', { name: CONSENT }).check()
    await t.page.getByRole('button', { name: 'Open settings' }).click()
    const opened = (): Promise<string[]> => t.app.evaluate(() => (globalThis as unknown as { opened: string[] }).opened)
    await expect.poll(opened).toEqual(['ms-settings:privacy-microphone'])
    // The main process allow-list refuses any other page.
    await t.page.evaluate(() => (window as unknown as { tala: { openSettingsPage(p: string): Promise<unknown> } }).tala.openSettingsPage('https://example.invalid'))
    expect(await opened()).toHaveLength(1)
  })

  test('960 x 600: record controls stay in view and the sidebar is the rail', async () => {
    t = await launch('recording-960x600')
    await expect.poll(() => t.page.evaluate(() => innerWidth >= 960 && innerWidth <= 962 && innerHeight >= 600 && innerHeight <= 602)).toBe(true) // content area, not the frame
    await expect(t.page.getByRole('button', { name: /Stop/ })).toBeInViewport()
    await expect(t.page.locator('nav >> text=Meetings')).toBeHidden()
    expect(await t.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })

  test('sidebar shows at 1280 and folds to a 56 px rail below 1100', async () => {
    t = await launch('ready', 'light', [1280, 800])
    await expect(t.page.locator('nav >> text=Meetings')).toBeVisible()
    await t.app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(1000, 700))
    await expect(t.page.locator('nav >> text=Meetings')).toBeHidden()
    expect(await t.page.locator('nav').evaluate((n) => n.getBoundingClientRect().width)).toBe(56)
  })

  test('Stop stays in view with a very long notes text at 960 x 600', async () => {
    t = await launch('recording', 'light', [960, 600])
    await t.page.getByLabel('Notes').fill('line\n'.repeat(400))
    await expect(t.page.getByRole('button', { name: /Stop/ })).toBeInViewport()
    expect(await t.page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(true)
  })

  test('consent: Start recording is disabled until ticked, and a forced click does nothing', async () => {
    t = await launch('ready')
    const start = t.page.getByRole('button', { name: 'Start recording' })
    await expect(start).toBeDisabled()
    await start.click({ force: true })
    await expect(t.page.getByRole('timer')).toHaveCount(0)
    await t.page.getByRole('checkbox', { name: CONSENT }).check()
    await expect(start).toBeEnabled()
    await t.page.getByRole('checkbox', { name: CONSENT }).uncheck()
    await expect(start).toBeDisabled()
  })
})

test.describe('screenshots', () => {
  for (const theme of ['light', 'dark'] as const) {
    for (const s of SCENARIOS) {
      test(`${s} ${theme}`, async () => {
        t = await launch(s, theme, [1280, 800])
        if (['no-computer-audio', 'no-microphone', 'mic-blocked', 'disk-full'].includes(s)) {
          await t.page.getByRole('checkbox', { name: CONSENT }).check()
          if (s === 'disk-full') await t.page.getByRole('button', { name: 'Start recording' }).click()
        }
        await t.page.waitForTimeout(1200)
        await t.page.screenshot({ path: `${SHOTS}/${s}-${theme}.png` })
      })
    }
  }
})
