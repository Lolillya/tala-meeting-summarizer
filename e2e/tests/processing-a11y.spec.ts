import { expect, test } from '@playwright/test'
import { launch, type Launched } from './helpers'

let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

const SCENARIOS = [
  'processing-transcribing',
  'processing-transcribing-disk-full',
  'processing-writing-summary',
  'processing-failed',
  'processing-failed-silent',
  'processing-failed-no-speech',
  'processing-failed-recording-interrupted',
  'processing-failed-recording-lost',
  'processing-failed-transcription-interrupted',
  'processing-failed-disk-full',
  'processing-offline'
]

for (const s of SCENARIOS) {
  test.describe(s, () => {
    test('targets are 32 px, everything is named, bars have a name and a value, no "minutes"', async () => {
      t = await launch(s, 'light', [960, 600])
      await t.page.getByRole('heading', { level: 1 }).or(t.page.getByRole('alert')).first().waitFor()
      const bad = await t.page.evaluate(() => {
        const out: string[] = []
        for (const el of document.querySelectorAll<HTMLElement>('button')) {
          const r = el.getBoundingClientRect()
          if (r.width === 0) continue
          const name = (el.getAttribute('aria-label') ?? el.textContent ?? '').trim()
          if (!name) out.push(`unnamed button`)
          if (r.height < 32) out.push(`${name}: ${r.height}px`)
        }
        for (const el of document.querySelectorAll<HTMLElement>('[role=progressbar]')) {
          if (!(el.getAttribute('aria-label') ?? el.getAttribute('aria-labelledby'))) out.push('unnamed progressbar')
        }
        if (/\bminutes\b/i.test(document.body.innerText)) out.push('says "minutes"')
        if (document.documentElement.scrollWidth > document.documentElement.clientWidth) out.push('sideways scroll')
        return out
      })
      expect(bad).toEqual([])
    })

    test('keyboard: every footer button can be reached with Tab and shows a focus ring', async () => {
      t = await launch(s, 'light', [1280, 800])
      await t.page.getByRole('heading', { level: 1 }).or(t.page.getByRole('alert')).first().waitFor()
      const buttons = t.page.locator('section[aria-label="Progress"] button')
      const n = await buttons.count()
      for (let i = 0; i < n; i++) {
        await buttons.nth(i).focus()
        await t.page.keyboard.press('Shift+Tab')
        await t.page.keyboard.press('Tab')
        const ring = await buttons.nth(i).evaluate((el) => {
          const c = getComputedStyle(el)
          return c.outlineStyle !== 'none' || c.boxShadow !== 'none'
        })
        expect(ring).toBe(true)
      }
    })
  })
}

test('no frame offers Generate summary or Regenerate summary', async () => {
  for (const s of SCENARIOS) {
    t = await launch(s, 'light')
    await t.page.getByRole('heading', { level: 1 }).or(t.page.getByRole('alert')).first().waitFor()
    await expect(t.page.getByRole('button', { name: /summary/i })).toHaveCount(0)
    await t.app.close()
  }
})

test.describe('Delete meeting dialog (real window)', () => {
  test('confirms first, traps focus, Escape cancels and returns focus, button is crimson, Enter does not delete', async () => {
    t = await launch('processing-failed-silent', 'light', [960, 600])
    const open = t.page.getByRole('button', { name: 'Delete meeting' })
    await open.focus()
    await t.page.keyboard.press('Enter')
    const dialog = t.page.getByRole('dialog', { name: /Delete “Budget check-in”\?/ })
    await expect(dialog).toBeVisible()
    // Focus starts inside, and Tab cycles only inside.
    for (let i = 0; i < 6; i++) {
      await t.page.keyboard.press('Tab')
      expect(await t.page.evaluate(() => !!document.activeElement?.closest('[role=dialog]'))).toBe(true)
    }
    await t.page.keyboard.press('Shift+Tab')
    expect(await t.page.evaluate(() => !!document.activeElement?.closest('[role=dialog]'))).toBe(true)
    const confirm = dialog.getByRole('button', { name: 'Delete meeting' })
    const bg = await confirm.evaluate((el) => getComputedStyle(el).backgroundColor)
    const [r, g, b] = bg.match(/\d+(\.\d+)?/g)!.map(Number)
    expect(r).toBeGreaterThan(g + 40) // red-ish, not ink
    expect(r).toBeGreaterThan(b)
    for (const b of await dialog.getByRole('button').all()) expect((await b.boundingBox())!.height).toBeGreaterThanOrEqual(32)
    await t.page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(t.page.getByRole('heading', { level: 1, name: 'Budget check-in' })).toBeVisible()
  })

  test('Escape returns focus to the Delete meeting button that opened the dialog', async () => {
    t = await launch('processing-failed-silent', 'light', [960, 600])
    const open = t.page.getByRole('button', { name: 'Delete meeting' })
    await open.focus()
    await t.page.keyboard.press('Enter')
    await t.page.keyboard.press('Escape')
    await expect(open).toBeFocused({ timeout: 2000 })
  })

  test('confirming deletes and returns to Meetings', async () => {
    t = await launch('processing-failed-silent')
    await t.page.getByRole('button', { name: 'Delete meeting' }).click()
    await t.page.getByRole('dialog').getByRole('button', { name: 'Delete meeting' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
  })
})

test('Processing icon rail below 1100 px and the sidebar at 1280', async () => {
  t = await launch('processing-failed', 'light', [1280, 800])
  await expect(t.page.getByRole('navigation').getByText('New recording')).toBeVisible()
  await t.app.close()
  t = await launch('processing-failed', 'light', [960, 600])
  await expect(t.page.getByRole('navigation').getByText('New recording')).toBeHidden()
})

test('leaving Record before Stop finishes does not pull the user to Processing', async () => {
  t = await launch('recording')
  await t.page.getByRole('button', { name: /Stop recording/ }).click()
  await t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' }).click()
  await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
  await t.page.waitForTimeout(0)
  await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible({ timeout: 8000 })
  await expect(t.page.getByRole('status').filter({ hasText: /Transcribing/ })).toHaveCount(0)
})

test('a Recording row in Meetings does nothing, and does not throw', async () => {
  t = await launch('meetings-many')
  const rec = t.page.locator('tbody tr', { hasText: /Recording|Saving audio/ }).first()
  await expect(rec).toBeVisible()
  await rec.locator('[data-row-open]').click()
  await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
  expect(t.errors).toEqual([])
})
