import { expect, test } from '@playwright/test'
import { launch, type Launched } from './helpers'

let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

const CONSENT = /I've told everyone/
const SCENARIOS = ['ready', 'recording', 'stopping', 'mic-silent', 'no-computer-audio', 'no-microphone', 'mic-blocked', 'offline']

test.describe('keyboard and focus', () => {
  test('a keyboard alone can tick consent and start a recording, and every stop shows a focus ring', async () => {
    t = await launch('ready')
    const rings: string[] = []
    const seen: string[] = []
    for (let i = 0; i < 8; i++) {
      await t.page.keyboard.press('Tab')
      const info = await t.page.evaluate(() => {
        const el = document.activeElement as HTMLElement
        const cs = getComputedStyle(el)
        const name = el.getAttribute('aria-label') ?? el.id ?? el.tagName
        return { name, ring: cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 1.5, tag: el.tagName }
      })
      seen.push(info.name)
      if (!info.ring) rings.push(info.name)
    }
    expect(rings, `no visible focus ring on: ${rings.join(', ')} (order: ${seen.join(' > ')})`).toEqual([])

    await t.page.getByRole('checkbox', { name: CONSENT }).focus()
    await t.page.keyboard.press('Space')
    await expect(t.page.getByRole('checkbox', { name: CONSENT })).toBeChecked()
    await t.page.getByRole('button', { name: 'Start recording' }).focus()
    await t.page.keyboard.press('Enter')
    await expect(t.page.getByRole('timer', { name: 'Recording time' })).toBeVisible()
  })

  test('Stop recording is reachable and works from the keyboard', async () => {
    t = await launch('recording')
    await t.page.getByRole('button', { name: /Stop recording/ }).focus()
    await t.page.keyboard.press('Enter')
    await expect(t.page.getByText('Saving audio').first()).toBeVisible()
  })
})

test.describe('targets, labels and announcements', () => {
  for (const s of SCENARIOS) {
    test(`buttons and fields are at least 32 px high and named: ${s}`, async () => {
      t = await launch(s, 'light', [1280, 800])
      const bad = await t.page.evaluate(() => {
        const out: string[] = []
        for (const el of document.querySelectorAll<HTMLElement>('button, input:not([type=checkbox]), textarea, [role=checkbox]')) {
          const r = el.getBoundingClientRect()
          if (r.width === 0 || r.height === 0) continue
          const name = (el.getAttribute('aria-label') ?? el.textContent ?? '').trim() || (el.id && document.querySelector(`label[for="${el.id}"]`)?.textContent) || ''
          if (!name) out.push(`unnamed ${el.tagName}#${el.id}`)
          const isCheckbox = el.getAttribute('role') === 'checkbox'
          // The checkbox box is 20 px, but its label is part of the click target.
          if (!isCheckbox && r.height < 32) out.push(`${name}: ${r.height}px high`)
        }
        return out
      })
      expect(bad).toEqual([])
    })
  }

  test('the consent label is part of the click target', async () => {
    t = await launch('ready')
    await t.page.getByText(CONSENT).click()
    await expect(t.page.getByRole('checkbox', { name: CONSENT })).toBeChecked()
    const row = await t.page.getByText(CONSENT).boundingBox()
    expect(row?.height ?? 0).toBeGreaterThanOrEqual(20)
  })

  test('problems are announced (alert) and the recording state is a status region', async () => {
    t = await launch('mic-blocked')
    await t.page.getByRole('checkbox', { name: CONSENT }).check()
    await expect(t.page.getByRole('alert')).toContainText('Windows is blocking your microphone')

    await t.app.close()
    t = await launch('mic-silent')
    await expect(t.page.getByRole('alert')).toContainText('Your mic is silent')
    await expect(t.page.getByRole('status')).toContainText('Recording')
  })

  test('the Recording status region exists before its text changes, so a screen reader announces Saving audio', async () => {
    t = await launch('recording')
    const status = t.page.getByRole('status')
    await expect(status).toContainText('Recording')
    await t.page.getByRole('button', { name: /Stop recording/ }).click()
    await expect(status).toContainText('Saving audio')
  })

  test('meters expose their level', async () => {
    t = await launch('recording')
    await expect(t.page.getByRole('meter', { name: 'Your mic level' })).toHaveAttribute('aria-valuenow', /\d+/)
    await expect(t.page.getByRole('meter', { name: 'Computer audio level' })).toBeVisible()
  })
})

test.describe('wording', () => {
  for (const s of SCENARIOS) {
    test(`no "minutes", and Tala is written as Tala: ${s}`, async () => {
      t = await launch(s)
      const text = await t.page.locator('body').innerText()
      expect(text).not.toMatch(/\bminutes\b/i)
      expect(text).not.toMatch(/\bTALA\b|\bTala app\b|\bTala AI\b/)
    })
  }

  test('labels are exactly as designed (ready)', async () => {
    t = await launch('ready')
    for (const label of ['New recording', 'Title', 'Attendees', 'Agenda and notes', 'Sound check', 'Your mic', 'Computer audio', 'Start recording', 'Meetings', 'Settings', 'Audio stays on this PC']) {
      await expect(t.page.getByText(label, { exact: true }).first()).toBeVisible()
    }
    await expect(t.page.getByText("I've told everyone in the meeting that it's being recorded")).toBeVisible()
    await expect(t.page.getByText('Tick the consent box to start')).toBeVisible()
  })
})

test.describe('awkward titles', () => {
  test('a title with / : ? * and quotes is shown as typed and starts a recording', async () => {
    t = await launch('ready')
    const title = 'Q4 / budget: what? * "final" <b>x</b>'
    await t.page.getByLabel('Title').fill(title)
    await t.page.getByRole('checkbox', { name: CONSENT }).check()
    await t.page.getByRole('button', { name: 'Start recording' }).click()
    await expect(t.page.getByRole('heading', { level: 1 })).toHaveText(title)
    expect(await t.page.locator('h1 b').count()).toBe(0)
  })

  // BUG (frontend-dev): the h1 and the Started line have no break-words/min-w-0. Remove test.fail when fixed.
  test.fail('a 200-character title with no spaces does not push the page sideways at 960 x 600', async () => {
    t = await launch('ready', 'light', [960, 600])
    await t.page.getByLabel('Title').fill('W'.repeat(200))
    await t.page.getByLabel('Attendees').fill('N'.repeat(300))
    await t.page.getByRole('checkbox', { name: CONSENT }).check()
    await t.page.getByRole('button', { name: 'Start recording' }).click()
    await expect(t.page.getByRole('timer')).toBeVisible()
    const overflow = await t.page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    expect(overflow, 'horizontal overflow in px').toBeLessThanOrEqual(0)
    await expect(t.page.getByRole('button', { name: /Stop recording/ })).toBeInViewport()
  })

  test('the ready screen fits 960 x 600 with the record controls in view', async () => {
    t = await launch('ready', 'light', [960, 600])
    await expect(t.page.getByRole('button', { name: 'Start recording' })).toBeInViewport()
    await expect(t.page.getByRole('checkbox', { name: CONSENT })).toBeInViewport()
    expect(await t.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
})
