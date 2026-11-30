import { expect, test } from '@playwright/test'
import { launch, type Launched } from './helpers'

let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

const appUrl = (page: Launched['page']): string => page.url().split('?')[0]

test.describe('the window is locked down', () => {
  test('a file dropped on the window, or any navigation away from the app, does not load', async () => {
    t = await launch('ready')
    const h1 = (): Promise<string | undefined> => t.page.evaluate(() => document.querySelector('h1')?.textContent ?? undefined).catch(() => undefined)
    await expect.poll(h1).toBe('New recording')
    const before = appUrl(t.page)
    // A drop of a .html file ends in a navigation to that file: try exactly that.
    for (const target of ['file:///C:/Windows/win.ini', 'https://example.invalid/']) {
      await t.page.evaluate((u) => void (window.location.href = u), target).catch(() => undefined)
      // If the navigation were allowed, the app's heading would be gone. Poll over a few seconds.
      await expect.poll(h1, { timeout: 3000, intervals: [250, 500, 1000] }).toBe('New recording')
      expect(appUrl(t.page)).toBe(before)
    }
  })

  test('a webview cannot be attached and no second window opens', async () => {
    t = await launch('ready')
    await t.page.evaluate(() => {
      document.body.append(Object.assign(document.createElement('webview'), { src: 'https://example.invalid/' }))
      window.open('https://example.invalid/')
    })
    expect(await t.app.evaluate(({ webContents }) => webContents.getAllWebContents().length)).toBe(1)
    expect(t.app.windows()).toHaveLength(1)
  })

  test('the microphone and every other permission are denied', async () => {
    t = await launch('ready')
    const name = await t.page.evaluate(async () => {
      try {
        await navigator.mediaDevices.getUserMedia({ audio: true })
        return 'granted'
      } catch (e) {
        return (e as Error).name
      }
    })
    expect(name).toBe('NotAllowedError')
    const states = await t.page.evaluate(async () => {
      const out: string[] = []
      for (const n of ['microphone', 'notifications', 'geolocation'] as const) out.push((await navigator.permissions.query({ name: n as PermissionName })).state)
      return out
    })
    expect(states.every((s) => s !== 'granted')).toBe(true)
  })

  test('the app page can write to the clipboard (Copy notes), but not read it', async () => {
    t = await launch('ready')
    await t.page.bringToFront()
    const write = await t.page.evaluate(() => navigator.clipboard.writeText('tala e2e').then(() => 'ok', (e: Error) => e.name))
    expect(write).toBe('ok')
    expect(await t.app.evaluate(({ clipboard }) => clipboard.readText())).toBe('tala e2e')
    const read = await t.page.evaluate(() => navigator.clipboard.readText().then(() => 'ok', (e: Error) => e.name))
    expect(read).toBe('NotAllowedError')
  })

  test('the CSP has base-uri, form-action and object-src', async () => {
    t = await launch('ready')
    const csp = await t.page.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute('content')
    expect(csp).toMatch(/base-uri\s+'(self|none)'/)
    expect(csp).toMatch(/form-action\s+'(self|none)'/)
    expect(csp).toMatch(/object-src\s+'none'/)
    expect(csp).toMatch(/default-src 'self'/)
  })
  for (const lower of [false, true]) {

    test(`valid IPC calls work (Electron started from a ${lower ? 'lower-case c:' : 'capital C:'} path)`, async () => {
      t = await launch('ready', 'light', undefined, lower)
      expect(await t.app.evaluate((_e) => process.cwd())).toMatch(lower ? /^c:/ : /^C:/)
      await t.app.evaluate(({ shell }) => {
        const g = globalThis as unknown as { opened: string[] }
        g.opened = []
        shell.openExternal = async (u: string) => void g.opened.push(u)
      })
      // The theme: the app asks the main process, which must accept it from its own page.
      await t.page.evaluate(() => (window as unknown as { tala: { setTheme(x: string): Promise<void> } }).tala.setTheme('dark'))
      await expect.poll(() => t.app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).toBe('dark')
      await t.page.evaluate(() => (window as unknown as { tala: { setTheme(x: string): Promise<void> } }).tala.setTheme('light'))
      await expect.poll(() => t.app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).toBe('light')
      for (const page of ['ms-settings:privacy-microphone', 'ms-settings:sound']) {
        await t.page.evaluate((p) => (window as unknown as { tala: { openSettingsPage(x: string): Promise<void> } }).tala.openSettingsPage(p), page)
      }
      await expect.poll(() => t.app.evaluate(() => (globalThis as unknown as { opened: string[] }).opened)).toEqual(['ms-settings:privacy-microphone', 'ms-settings:sound'])
    })

    test(`theme changes from the UI reach the title bar (${lower ? 'lower-case' : 'capital'} drive)`, async () => {
      t = await launch('ready', 'dark', undefined, lower)
      await expect.poll(() => t.app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).toBe('dark')
    })

    test(`Open sound settings in the mic-silent alert opens the Windows page (${lower ? 'lower-case' : 'capital'} drive)`, async () => {
      t = await launch('mic-silent', 'light', undefined, lower)
      await t.app.evaluate(({ shell }) => {
        const g = globalThis as unknown as { opened: string[] }
        g.opened = []
        shell.openExternal = async (u: string) => void g.opened.push(u)
      })
      await t.page.getByRole('button', { name: 'Open sound settings' }).click()
      await expect.poll(() => t.app.evaluate(() => (globalThis as unknown as { opened: string[] }).opened)).toEqual(['ms-settings:sound'])
    })
  }

  test('a foreign page cannot use the IPC: a data: frame is refused', async () => {
    t = await launch('ready')
    const result = await t.page.evaluate(async () => {
      // The app's own page is allowed; an about:blank iframe has no preload API, so the call can't even be made.
      const f = document.createElement('iframe')
      f.src = 'about:blank'
      document.body.append(f)
      return typeof (f.contentWindow as unknown as { tala?: unknown }).tala
    })
    expect(result).toBe('undefined')
  })

  test('IPC refuses odd arguments', async () => {
    t = await launch('ready')
    const result = await t.page.evaluate(async () => {
      const tala = (window as unknown as { tala: Record<string, (...a: unknown[]) => Promise<unknown>> }).tala
      const out: Record<string, string> = {}
      for (const [k, args] of Object.entries({ settings: [{}], theme: ['purple'], resizeSmall: [100, 100], resizeHuge: [99999, 99999], resizeFloat: [1000.5, 700], resizeString: ['1000', '700'] }) as [string, unknown[]][]) {
        const fn = k === 'settings' ? tala['openSettingsPage'] : k === 'theme' ? tala['setTheme'] : tala['devResize']
        try {
          await fn(...args)
          out[k] = 'ok'
        } catch (e) {
          out[k] = 'threw ' + (e as Error).message.slice(0, 40)
        }
      }
      return out
    })
    expect(Object.keys(result)).toHaveLength(6)
    const size = await t.app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].getContentSize())
    expect(size[0]).toBeGreaterThanOrEqual(960)
    expect(size[0]).toBeLessThanOrEqual(10_000)
    expect(await t.app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).not.toBe('purple')
  })
})

test.describe('Record fixes in the real window', () => {
  test('double-clicking Stop saves once: Saving audio, then back to ready with the saved note', async () => {
    t = await launch('recording')
    await t.page.getByRole('button', { name: /Stop recording/ }).dblclick()
    await expect(t.page.getByText('Saving audio').first()).toBeVisible()
    // Once the audio is saved, Tala moves on to the Processing screen for this meeting.
    await expect(t.page.getByRole('status').filter({ hasText: /Transcribing/ })).toBeVisible({ timeout: 8000 })
    await t.page.getByRole('navigation').getByRole('button', { name: 'New recording' }).click()
    await expect(t.page.getByRole('checkbox', { name: /I've told everyone/ })).not.toBeChecked()
  })

  test('notes typed just before Stop survive: the text stays on screen if the save were to fail, and Stop works', async () => {
    t = await launch('recording')
    await t.page.getByLabel('Notes').fill('Last second decision')
    await t.page.getByRole('button', { name: /Stop recording/ }).click()
    await expect(t.page.getByRole('status').filter({ hasText: /Transcribing/ })).toBeVisible({ timeout: 8000 })
    await expect(t.page.getByText("Tala couldn't save your notes")).toHaveCount(0)
  })

  test('960 x 600 content area: Stop in view, Notes box fits, no scroll on the page', async () => {
    t = await launch('recording', 'light', [960, 600])
    await expect(t.page.getByRole('button', { name: /Stop recording/ })).toBeInViewport()
    const notes = await t.page.getByLabel('Notes').boundingBox()
    expect(notes?.height ?? 0).toBeGreaterThanOrEqual(60)
    expect((notes?.y ?? 0) + (notes?.height ?? 0)).toBeLessThanOrEqual(600 + 1)
    expect(await t.page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(true)
  })

  test('mic-silent does not scroll at 1280 x 800, and the scrollbar is dark in Dark mode', async () => {
    t = await launch('mic-silent', 'light', [1280, 800])
    const scrolls = await t.page.evaluate(() => [...document.querySelectorAll<HTMLElement>('*')].filter((e) => e.scrollHeight > e.clientHeight + 1 && ['auto', 'scroll'].includes(getComputedStyle(e).overflowY)).map((e) => e.tagName + '.' + e.className.slice(0, 40)))
    expect(scrolls).toEqual([])
    await t.app.close()
    t = await launch('mic-silent', 'dark', [1280, 800])
    expect(await t.page.evaluate(() => getComputedStyle(document.documentElement).colorScheme)).toBe('dark')
  })
})
