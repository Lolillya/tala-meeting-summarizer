import { expect, test } from '@playwright/test'
import { launch, type Launched } from './helpers'

let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

const main = (page: Launched['page']) => page.locator('main')
const statusOf = (page: Launched['page']) => page.getByRole('status', { name: 'Meeting status' })

test.describe('summary only on request', () => {
  test('a meeting at Transcript ready stays there, however long it is open, until Generate summary is pressed', async () => {
    t = await launch('meeting-transcript-ready')
    await expect(t.page.getByRole('button', { name: 'Generate summary' })).toBeVisible()
    await t.page.waitForTimeout(6000)
    await expect(statusOf(t.page)).toHaveText(/Transcript ready/)
    await expect(t.page.getByRole('button', { name: 'Generate summary' })).toBeVisible()
    await expect(t.page.getByText(/Writing summary/)).toHaveCount(0)
    expect(t.errors).toEqual([])
  })

  test('Generate summary shows Writing summary, then the finished summary, with Regenerate available', async () => {
    t = await launch('meeting-transcript-ready')
    await t.page.getByRole('button', { name: 'Generate summary' }).click()
    await expect(t.page.getByRole('status').filter({ hasText: 'Writing summary' })).toBeVisible()
    await expect(t.page.getByText('Only the transcript text goes to Claude. Your audio stays on this PC.')).toBeVisible()
    await expect(t.page.getByRole('heading', { level: 2, name: 'Overview' })).toBeVisible({ timeout: 15_000 })
    await expect(statusOf(t.page)).toHaveText(/Done/)
    await expect(t.page.getByRole('button', { name: 'Regenerate summary' })).toBeVisible()
    expect(t.errors).toEqual([])
  })

  test('Regenerate summary shows Writing summary and comes back to Done', async () => {
    t = await launch('meeting-summary')
    await t.page.getByRole('button', { name: 'Regenerate summary' }).click()
    await expect(t.page.getByRole('status').filter({ hasText: 'Writing summary' })).toBeVisible()
    await expect(statusOf(t.page)).toHaveText(/Done/, { timeout: 15_000 })
    await expect(t.page.getByRole('button', { name: 'Regenerate summary' })).toBeVisible()
  })

  test('a failed summary stays failed until the user presses Try again, which ends in Done', async () => {
    t = await launch('meeting-summary-failed')
    await t.page.waitForTimeout(1500)
    await expect(statusOf(t.page)).toHaveText(/Summary failed/)
    await t.page.getByRole('button', { name: 'Try again' }).click()
    await expect(statusOf(t.page)).toHaveText(/Done/, { timeout: 15_000 })
  })

  test('a Meetings row opens the meeting, and Generate summary there writes it and the list then shows Done', async () => {
    t = await launch('meetings')
    await t.page.getByRole('button', { name: 'Hiring sync: QA lead', exact: true }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Hiring sync: QA lead' })).toBeVisible()
    await expect(statusOf(t.page)).toHaveText(/Transcript ready/)
    await t.page.getByRole('button', { name: 'Generate summary' }).click()
    await expect(t.page.getByRole('heading', { level: 2, name: 'Overview' })).toBeVisible({ timeout: 15_000 })
    await t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' }).click()
    await expect(t.page.getByRole('row').filter({ hasText: 'Hiring sync: QA lead' }).getByText('Done')).toBeVisible()
    expect(t.errors).toEqual([])
  })

  test('a meeting just recorded goes Record, Processing, Meeting, and only then waits for Generate summary', async () => {
    t = await launch('recording')
    await t.page.getByRole('button', { name: 'Stop recording' }).click()
    await expect(t.page.getByRole('status').filter({ hasText: /Transcribing/ })).toBeVisible({ timeout: 10_000 })
    await expect(t.page.getByRole('button', { name: 'Generate summary' })).toBeVisible({ timeout: 25_000 })
    await t.page.waitForTimeout(2000)
    await expect(statusOf(t.page)).toHaveText(/Transcript ready/)
    await t.page.getByRole('button', { name: 'Generate summary' }).click()
    await expect(t.page.getByRole('heading', { level: 2, name: 'Overview' })).toBeVisible({ timeout: 15_000 })
  })
})

test.describe('menus and dialogs with the keyboard', () => {
  test('Export opens with Enter, moves with the arrows, closes with Escape and gives focus back', async () => {
    t = await launch('meeting-summary')
    const exportButton = t.page.getByRole('button', { name: 'Export' })
    await exportButton.focus()
    await t.page.keyboard.press('Enter')
    await expect(t.page.getByRole('menuitem', { name: /Markdown/ })).toBeFocused()
    await t.page.keyboard.press('ArrowDown')
    await expect(t.page.getByRole('menuitem', { name: /Word document/ })).toBeFocused()
    await t.page.keyboard.press('End')
    await expect(t.page.getByRole('menuitem', { name: /Save to the meeting folder/ })).toBeFocused()
    await t.page.keyboard.press('Escape')
    await expect(t.page.getByRole('menuitem')).toHaveCount(0)
    await expect(exportButton).toBeFocused()
  })

  test('Export, Markdown shows what was saved, and Save to the meeting folder shows both files', async () => {
    t = await launch('meeting-summary')
    await t.page.getByRole('button', { name: 'Export' }).click()
    await t.page.getByRole('menuitem', { name: /Markdown/ }).click()
    await expect(t.page.getByText('Saved 2026-11-24 1000 Weekly product sync.md')).toBeVisible()
    await t.page.getByRole('button', { name: 'Export' }).click()
    await t.page.getByRole('menuitem', { name: /Save to the meeting folder/ }).click()
    await expect(t.page.getByText('Saved summary.docx and summary.txt in the meeting folder')).toBeVisible()
  })

  test('More opens with Enter; Edit details opens the dialog with focus inside; Escape closes it and focus returns to More', async () => {
    t = await launch('meeting-summary')
    const more = t.page.getByRole('button', { name: 'More actions' })
    await more.focus()
    await t.page.keyboard.press('Enter')
    await expect(t.page.getByRole('menuitem', { name: 'Open folder' })).toBeFocused()
    await t.page.keyboard.press('ArrowDown')
    await expect(t.page.getByRole('menuitem', { name: 'Edit details' })).toBeFocused()
    await t.page.keyboard.press('Enter')
    const dialog = t.page.getByRole('dialog', { name: 'Edit meeting details' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByRole('textbox', { name: 'Title' })).toBeFocused()
    // Tab stays inside the dialog.
    for (let i = 0; i < 8; i++) await t.page.keyboard.press('Tab')
    expect(await t.page.evaluate(() => document.activeElement?.closest('[role="dialog"]') !== null)).toBe(true)
    await t.page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(more).toBeFocused()
  })

  test('Edit details saves, and a failing save keeps what was typed', async () => {
    t = await launch('meeting-summary')
    await t.page.getByRole('button', { name: 'More actions' }).click()
    await t.page.getByRole('menuitem', { name: 'Edit details' }).click()
    await t.page.getByRole('textbox', { name: 'Title' }).fill('Product sync, week 48')
    await t.page.getByRole('button', { name: 'Save changes' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Product sync, week 48' })).toBeVisible()
    await t.app.close()

    t = await launch('meeting-edit-fails')
    await t.page.getByRole('button', { name: 'More actions' }).click()
    await t.page.getByRole('menuitem', { name: 'Edit details' }).click()
    await t.page.getByRole('textbox', { name: 'Title' }).fill('Renamed')
    await t.page.getByRole('button', { name: 'Save changes' }).click()
    await expect(t.page.getByRole('dialog').getByRole('alert')).toHaveText("Tala couldn't save these changes. Try again in a moment.")
    await expect(t.page.getByRole('textbox', { name: 'Title' })).toHaveValue('Renamed')
  })

  test('Edit details checks the length of a field and names it', async () => {
    t = await launch('meeting-edit-details')
    await t.page.getByRole('textbox', { name: 'Title' }).fill('x'.repeat(201))
    await t.page.getByRole('button', { name: 'Save changes' }).click()
    await expect(t.page.getByText('Use 200 characters or fewer. This is 201.')).toBeVisible()
    await expect(t.page.getByRole('textbox', { name: 'Title' })).toBeFocused()
  })

  test('Delete asks first: Cancel keeps the meeting and returns focus; Delete meeting goes to Meetings', async () => {
    t = await launch('meeting-summary')
    const more = t.page.getByRole('button', { name: 'More actions' })
    await more.click()
    await t.page.getByRole('menuitem', { name: 'Delete meeting' }).click()
    const dialog = t.page.getByRole('dialog', { name: 'Delete “Weekly product sync”?' })
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(more).toBeFocused()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Weekly product sync' })).toBeVisible()
    await more.click()
    await t.page.getByRole('menuitem', { name: 'Delete meeting' }).click()
    await t.page.getByRole('dialog').getByRole('button', { name: 'Delete meeting' }).click()
    await expect(t.page.getByRole('heading', { level: 1, name: 'Meetings' })).toBeVisible()
    expect(t.errors).toEqual([])
  })
})

test.describe('the audio player', () => {
  test('plays a clock with the seam in place: the position moves, and seeking works from the timeline and from a transcript line', async () => {
    t = await launch('meeting-audio')
    await expect(t.page.getByLabel(/^Position /)).toHaveText('14:02 / 42:10')
    await t.page.getByRole('button', { name: 'Play' }).click()
    await expect(t.page.getByLabel(/^Position /)).toHaveText(/^14:0[3-9] \/ 42:10$/, { timeout: 5000 })
    await t.page.getByRole('button', { name: 'Pause' }).click()
    await t.page.getByRole('slider').focus()
    await t.page.keyboard.press('Home')
    await expect(t.page.getByLabel(/^Position /)).toHaveText('00:00 / 42:10')
    await t.page.getByRole('button', { name: 'Jump to transcript' }).click()
    await t.page.getByRole('button', { name: /^Go to 03:/ }).first().click()
    await t.page.getByRole('tab', { name: 'Audio' }).click()
    await expect(t.page.getByLabel(/^Position /)).toHaveText(/^03:\d\d \/ 42:10$/)
  })
})

test.describe('size and wording', () => {
  const SCENES: [string, 'Summary' | 'Transcript' | 'Audio'][] = [
    ['meeting-transcript-ready', 'Summary'],
    ['meeting-summary', 'Summary'],
    ['meeting-summary', 'Transcript'],
    ['meeting-summary', 'Audio'],
    ['meeting-summary-failed', 'Summary'],
    ['meeting-regenerate-failed', 'Summary']
  ]
  for (const [scenario, tab] of SCENES) {
    test(`${scenario} · ${tab}: every control is at least 32 px, and the text never says minutes`, async () => {
      t = await launch(scenario, 'light', [960, 600])
      await t.page.getByRole('tab', { name: tab }).click()
      await expect(t.page.getByRole('tab', { selected: true })).toHaveText(tab)
      await t.page.waitForTimeout(300)
      const small = await main(t.page)
        .locator('button, [role="tab"], [role="radio"], [role="slider"], input, textarea, a')
        .evaluateAll((els) =>
          els
            .filter((e) => e instanceof HTMLElement && e.offsetParent !== null)
            .map((e) => {
              const box = e.getBoundingClientRect()
              return { name: e.getAttribute('aria-label') ?? e.textContent?.trim().slice(0, 30) ?? e.tagName, width: box.width, height: box.height }
            })
            .filter((b) => b.height < 31.5 || b.width < 31.5)
        )
      expect(small).toEqual([])
      expect(await t.page.locator('main').innerText()).not.toMatch(/(?<!within \d+ )minutes/i)
    })
  }

  test('menu items are 32 px tall or more', async () => {
    t = await launch('meeting-export-menu', 'light', [960, 600])
    const sizes = await t.page.getByRole('menuitem').evaluateAll((els) => els.map((e) => e.getBoundingClientRect().height))
    expect(sizes).toHaveLength(5)
    for (const h of sizes) expect(h).toBeGreaterThanOrEqual(31.5)
    await t.page.keyboard.press('Escape')
    await t.page.getByRole('button', { name: 'More actions' }).click()
    const more = await t.page.getByRole('menuitem').evaluateAll((els) => els.map((e) => e.getBoundingClientRect().height))
    expect(more).toHaveLength(3)
    for (const h of more) expect(h).toBeGreaterThanOrEqual(31.5)
  })

  test('below 1100 px the sidebar is the 56 px icon rail, and from 1100 px it is the full sidebar', async () => {
    t = await launch('meeting-summary', 'light', [960, 600])
    expect(await t.page.evaluate(() => document.querySelector('nav')?.getBoundingClientRect().width)).toBe(56)
    await t.app.close()
    t = await launch('meeting-summary', 'light', [1280, 800])
    expect(await t.page.evaluate(() => document.querySelector('nav')?.getBoundingClientRect().width)).toBe(232)
  })
})
