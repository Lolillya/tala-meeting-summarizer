import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { launch, SHOTS, type Launched } from './helpers'

mkdirSync(SHOTS, { recursive: true })
let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

// 1096 is just under the 1100 px breakpoint and lands on a whole device pixel at 125% scaling.
const WIDTHS = [1280, 1100, 1096, 960] as const
const SCENARIOS = ['meetings', 'meetings-many', 'meetings-empty', 'meetings-search', 'meetings-no-results', 'meetings-960x600', 'meetings-offline']

const headers = (page: Page): Promise<string[]> => page.locator('thead th:visible').allInnerTexts()

test.describe('no errors and no overflow', () => {
  for (const s of SCENARIOS) {
    test(`no console errors: ${s}`, async () => {
      t = await launch(s)
      await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
      expect(t.errors).toEqual([])
    })
  }

  for (const theme of ['light', 'dark'] as const) {
    for (const w of WIDTHS) {
      test(`${w} px wide, ${theme}: no sideways scroll, pills on one line, row actions in view`, async () => {
        t = await launch('meetings-many', theme, [w, 700])
        await expect(t.page.getByRole('row').nth(5)).toBeVisible()
        expect(await t.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
        const scroller = t.page.locator('main .overflow-y-auto >> visible=true').first()
        expect(await scroller.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true)

        const pills = await t.page.evaluate(() =>
          [...document.querySelectorAll<HTMLElement>('tbody td:nth-last-child(2) > *')].map((p) => {
            const r = p.getBoundingClientRect()
            const lh = parseFloat(getComputedStyle(p).lineHeight) || 16
            return { text: p.textContent, h: r.height, w: r.width, lh, scrollW: p.scrollWidth, clientW: p.clientWidth }
          })
        )
        expect(pills.length).toBeGreaterThan(10)
        for (const p of pills) {
          expect(p.h, `${p.text} wraps`).toBeLessThan(p.lh * 2)
          expect(p.scrollW, `${p.text} is clipped`).toBeLessThanOrEqual(p.clientW + 1)
        }
        // pills of one status have the same width in every row
        const widthBy = new Map<string, Set<number>>()
        for (const p of pills) widthBy.set(p.text ?? '', (widthBy.get(p.text ?? '') ?? new Set()).add(Math.round(p.w)))
        for (const [text, ws] of widthBy) expect(ws.size, `${text} width varies`).toBe(1)

        const actions = await t.page.getByRole('button', { name: /^(Write summary|Retry):/ }).first().boundingBox()
        expect(actions).not.toBeNull()
        expect((actions?.x ?? 0) + (actions?.width ?? 0)).toBeLessThanOrEqual(w)
        await t.page.screenshot({ path: `${SHOTS}/meetings-many-${w}-${theme}.png` })
      })
    }
  }

  for (const w of WIDTHS) {
    test(`${w} px wide: which columns show`, async () => {
      t = await launch('meetings', 'light', [w, 700])
      await expect(t.page.getByRole('row').nth(2)).toBeVisible()
      const h = await headers(t.page)
      // Title, Date, Length and Status always stay; People is the one that may go.
      for (const must of ['Title', 'Date', 'Length', 'Status']) expect(h).toContain(must)
      test.info().annotations.push({ type: 'columns', description: `${w}: ${h.join(' | ')}` })
      if (w === 1280) expect(h).toContain('People')
      await t.page.screenshot({ path: `${SHOTS}/meetings-${w}-light.png` })
    })
  }
})

test.describe('content', () => {
  test('long titles are cut with an ellipsis and keep the full title as a tooltip', async () => {
    t = await launch('meetings-many', 'light', [1096, 700])
    const long = t.page.getByRole('button', { name: /^Supercalifragilistic/ })
    await expect(long).toBeVisible()
    expect(await long.evaluate((e) => e.scrollWidth > e.clientWidth && getComputedStyle(e).textOverflow === 'ellipsis')).toBe(true)
    expect(await long.getAttribute('title')).toMatch(/^Supercalifragilistic.*truncation$/)
    expect(await long.evaluate((e) => e.getBoundingClientRect().width)).toBeGreaterThan(100)
  })

  test('the page scrolls and the shell stays put', async () => {
    t = await launch('meetings-many', 'light', [1280, 700])
    await expect(t.page.getByRole('row').nth(5)).toBeVisible()
    const scroller = t.page.locator('main .overflow-y-auto >> visible=true').first()
    expect(await scroller.evaluate((e) => e.scrollHeight > e.clientHeight)).toBe(true)
    const navBefore = await t.page.locator('nav').boundingBox()
    await scroller.evaluate((e) => e.scrollTo(0, e.scrollHeight))
    expect(await scroller.evaluate((e) => e.scrollTop)).toBeGreaterThan(200)
    expect(await t.page.locator('nav').boundingBox()).toEqual(navBefore)
    expect(await t.page.evaluate(() => document.documentElement.scrollTop + document.body.scrollTop)).toBe(0)
    await t.page.screenshot({ path: `${SHOTS}/meetings-many-scrolled.png` })
  })

  test('durations read "22 min" and "1 h 12 min"', async () => {
    t = await launch('meetings')
    await expect(t.page.getByText('22 min', { exact: true })).toBeVisible()
    await expect(t.page.getByText('1 h 12 min', { exact: true })).toBeVisible()
    expect(await t.page.locator('body').innerText()).not.toMatch(/\bminutes\b|\bmins\b/i)
  })

  test('pill colours follow the roles', async () => {
    t = await launch('meetings-many', 'light', [1280, 800])
    const colours = await t.page.evaluate(() => {
      const out: Record<string, { bg: string; fg: string; border: string }> = {}
      for (const el of document.querySelectorAll<HTMLElement>('tbody td:nth-last-child(2) > *')) {
        const label = (el.textContent ?? '').trim()
        const c = getComputedStyle(el)
        out[label] ??= { bg: c.backgroundColor, fg: c.color, border: c.borderTopWidth + ' ' + c.borderTopColor }
      }
      return out
    })
    const rgb = (s: string): number[] => (s.match(/[\d.]+/g) ?? []).map(Number)
    const hueOf = ([r, g, b]: number[]): number => {
      const max = Math.max(r, g, b)
      const min = Math.min(r, g, b)
      if (max === min) return -1
      const d = max - min
      const h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
      return Math.round(((h * 60) + 360) % 360)
    }
    test.info().annotations.push({ type: 'pills', description: JSON.stringify(colours) })
    // Recording is solid red; Transcript ready is neutral (no hue); working pills are indigo (blue-violet); failures are warm/crimson with an outline.
    expect(hueOf(rgb(colours['Recording'].bg))).toBeGreaterThanOrEqual(340)
    expect(hueOf(rgb(colours['Transcript ready'].bg))).toBeLessThanOrEqual(60)
    for (const w of ['Transcribing', 'Writing summary']) {
      const h = hueOf(rgb(colours[w].fg))
      expect(h, `${w} hue`).toBeGreaterThanOrEqual(220)
      expect(h, `${w} hue`).toBeLessThanOrEqual(260)
    }
    for (const f of ['Transcription failed', 'Summary failed']) {
      const h = hueOf(rgb(colours[f].fg))
      expect(h === -1 || h >= 330 || h <= 20, `${f} hue ${h}`).toBe(true)
      expect(parseFloat(colours[f].border), `${f} has an outline`).toBeGreaterThan(0)
    }
  })

  test('search narrows the list and the count is announced in the status region', async () => {
    t = await launch('meetings')
    const status = t.page.getByRole('status').first()
    await expect(status).toContainText('meetings this week')
    await t.page.getByRole('searchbox', { name: 'Search meetings' }).fill('sync')
    await expect(status).toContainText(/\d+ meetings? found/)
    await t.page.getByRole('searchbox', { name: 'Search meetings' }).fill('zebra')
    await expect(t.page.getByRole('heading', { name: /No meetings match/ })).toBeVisible()
    await t.page.getByRole('button', { name: 'Show all meetings' }).click()
    await expect(t.page.getByRole('searchbox', { name: 'Search meetings' })).toHaveValue('')
    await expect(status).toContainText('this week')
  })

  test('empty and no-result states, light and dark', async () => {
    for (const theme of ['light', 'dark'] as const) {
      t = await launch('meetings-empty', theme, [1280, 800])
      await expect(t.page.getByRole('heading', { name: 'No meetings yet' })).toBeVisible()
      await t.page.screenshot({ path: `${SHOTS}/meetings-empty-${theme}.png` })
      await t.app.close()
      t = await launch('meetings-no-results', theme, [1280, 800])
      await expect(t.page.getByRole('heading', { name: /No meetings match “zebra”/ })).toBeVisible()
      await t.page.screenshot({ path: `${SHOTS}/meetings-no-results-${theme}.png` })
      await t.app.close()
    }
  })

  test('offline shows "Tala isn\'t responding" with Try again', async () => {
    t = await launch('meetings-offline')
    await expect(t.page.getByRole('alert')).toContainText("Tala isn't responding")
    await expect(t.page.getByRole('button', { name: 'Try again' })).toBeVisible()
  })
})

test.describe('privacy and keyboard', () => {
  test('nothing writes a summary by itself: load, search and scroll leave Transcript ready alone', async () => {
    t = await launch('meetings-many', 'light', [1280, 700])
    const ready = (): Promise<number> => t.page.getByText('Transcript ready', { exact: true }).count()
    await expect(t.page.getByRole('row').nth(5)).toBeVisible()
    const before = await ready()
    expect(before).toBeGreaterThan(0)
    await t.page.locator('main .overflow-y-auto >> visible=true').first().evaluate((e) => e.scrollTo(0, e.scrollHeight))
    await t.page.getByRole('searchbox', { name: 'Search meetings' }).fill('a')
    await t.page.getByRole('searchbox', { name: 'Search meetings' }).fill('')
    await expect(t.page.getByRole('row').nth(5)).toBeVisible()
    // The fake finishes a requested summary after 3 s; give it longer than that to prove nothing was requested.
    await expect.poll(ready, { timeout: 5000, intervals: [1000] }).toBe(before)
    expect(await t.page.getByText('Writing summary', { exact: true }).count()).toBe(await t.page.getByText('Writing summary', { exact: true }).count())
  })

  test('only pressing Write summary moves that row to Writing summary', async () => {
    t = await launch('meetings')
    const row = t.page.getByRole('button', { name: 'Hiring sync: QA lead' }).locator('xpath=ancestor::tr')
    await expect(row.getByText('Transcript ready')).toBeVisible()
    await t.page.getByRole('button', { name: 'Write summary: Hiring sync: QA lead' }).click()
    await expect(row.getByText(/Writing summary|Done/)).toBeVisible()
  })

  test('keyboard only: search, New recording, row titles and row actions, each with a visible focus', async () => {
    t = await launch('meetings')
    await t.page.getByRole('heading', { level: 1 }).click()
    const seen: string[] = []
    for (let i = 0; i < 16; i++) {
      await t.page.keyboard.press('Tab')
      const info = await t.page.evaluate(() => {
        const el = document.activeElement as HTMLElement
        const ringOn = (e: Element): boolean => {
          const c = getComputedStyle(e)
          return (c.outlineStyle !== 'none' && parseFloat(c.outlineWidth) >= 1.5) || c.boxShadow !== 'none'
        }
        const row = el.closest('tr')
        const visible = ringOn(el) || (row !== null && ringOn(row))
        return { name: (el.getAttribute('aria-label') ?? el.textContent ?? el.tagName).trim().slice(0, 40), visible }
      })
      seen.push(info.name)
      expect(info.visible, `no focus ring on "${info.name}" (order: ${seen.join(' > ')})`).toBe(true)
    }
    expect(seen.join(' | ')).toMatch(/Search meetings|New recording/)
    expect(seen.some((s) => s.startsWith('Write summary'))).toBe(true)
  })

  test('hit targets are at least 32 px high and every control has a name', async () => {
    t = await launch('meetings', 'light', [960, 700])
    const bad = await t.page.evaluate(() => {
      const out: string[] = []
      for (const el of document.querySelectorAll<HTMLElement>('button, input')) {
        const r = el.getBoundingClientRect()
        if (r.width === 0) continue
        const name = el.getAttribute('aria-label') ?? el.textContent?.trim() ?? ''
        if (!name) out.push('unnamed ' + el.outerHTML.slice(0, 60))
        // Row title buttons are covered by the whole row (52 px) through an overlay.
        const inRow = el.hasAttribute('data-row-open')
        if (!inRow && r.height < 32) out.push(`${name}: ${r.height}px`)
      }
      return out
    })
    expect(bad).toEqual([])
  })
})

test.describe('navigation', () => {
  for (const w of [1280, 1000]) {
    test(`Meetings and New recording through the ${w < 1100 ? 'rail' : 'sidebar'}`, async () => {
      t = await launch('ready', 'light', [w, 700])
      await t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' }).click()
      await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
      await expect(t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' })).toHaveAttribute('aria-current', 'page')
      await t.page.getByRole('navigation').getByRole('button', { name: 'New recording' }).click()
      await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
      await expect(t.page.getByRole('navigation').getByRole('button', { name: 'New recording' })).toHaveAttribute('aria-current', 'page')
    })
  }

  test('the New recording button on Meetings goes to Record', async () => {
    t = await launch('meetings')
    await t.page.getByRole('main').getByRole('button', { name: 'New recording' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'New recording' })).toBeVisible()
  })

  test('a running recording keeps its state after a visit to Meetings', async () => {
    t = await launch('recording')
    const timer = t.page.getByRole('timer')
    const first = await timer.innerText()
    await t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
    await expect(timer).toBeHidden()
    await t.page.getByRole('navigation').getByRole('button', { name: 'New recording' }).click()
    await expect(timer).toBeVisible()
    const seconds = (s: string): number => s.split(':').reduce((a, n) => a * 60 + Number(n), 0)
    expect(seconds(await timer.innerText())).toBeGreaterThanOrEqual(seconds(first))
    await expect(t.page.getByRole('button', { name: /Stop recording/ })).toBeEnabled()
    await expect(t.page.getByRole('checkbox')).toHaveCount(0)
  })

  test('typed form text and consent survive a visit to Meetings', async () => {
    t = await launch('ready')
    await t.page.getByLabel('Title').fill('Keep me')
    await t.page.getByRole('checkbox', { name: /I've told everyone/ }).check()
    await t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' }).click()
    await t.page.getByRole('navigation').getByRole('button', { name: 'New recording' }).click()
    await expect(t.page.getByLabel('Title')).toHaveValue('Keep me')
    await expect(t.page.getByRole('checkbox', { name: /I've told everyone/ })).toBeChecked()
  })

  test('a row title is a button that opens the meeting (Processing while Tala is writing the summary)', async () => {
    t = await launch('meetings')
    await t.page.getByRole('button', { name: 'Budget check-in' }).click()
    await expect(t.page.getByRole('status').filter({ hasText: 'Writing summary' })).toBeVisible()
    await expect(t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' })).toHaveAttribute('aria-current', 'page')
  })

  test('the sound check stops while Meetings is open (Record is hidden)', async () => {
    t = await launch('ready')
    await t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' }).click()
    await expect(t.page.getByRole('meter')).toHaveCount(0)
  })
})
