import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { launch, SHOTS, type Launched } from './helpers'

mkdirSync(SHOTS, { recursive: true })
let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

// Each Meeting scenario with the design frame it is compared with (docs/designs/<theme>/<file>.png).
const FRAMES = [
  ['meeting-transcript-ready', 'meeting-transcript-ready', 'Budget check-in', /Generate summary/],
  ['meeting-summary', 'meeting-summary', 'Weekly product sync', /Key decisions/],
  ['meeting-transcript', 'meeting-transcript', 'Weekly product sync', /Search this transcript|Let's talk about the consent wording/],
  ['meeting-audio', 'meeting-audio', 'Weekly product sync', /Your mic/],
  ['meeting-summary-failed', 'meeting-summary-failed', 'Vendor call: Kestrel Audio', /Tala couldn't write the summary/],
  ['meeting-regenerate-failed', 'meeting-regenerate-failed', 'Weekly product sync', /Tala couldn't write a new summary/],
  ['meeting-summary-960x600', 'meeting-summary-960x600', 'Weekly product sync', /Regenerate summary/],
  ['meeting-export-menu', 'meeting-export-menu', 'Weekly product sync', /Save to the meeting folder/],
  ['meeting-more-menu', 'meeting-more-menu', 'Weekly product sync', /Delete meeting/],
  ['meeting-edit-details', 'meeting-edit-details', 'Weekly product sync', /Edit meeting details/],
  ['meeting-delete-dialog', 'meeting-delete-dialog', 'Weekly product sync', /This can't be undone/]
] as const

const SIZES: [number, number][] = [
  [1280, 800],
  [960, 600]
]

for (const [scenario, file, title, text] of FRAMES) {
  for (const theme of ['light', 'dark'] as const) {
    for (const [w, h] of SIZES) {
      test(`${scenario} · ${theme} · ${w}x${h}`, async () => {
        t = await launch(scenario, theme, [w, h])
        // Menus and dialogs hide the page behind them from the accessibility tree, so look for what is visible.
        await expect(t.page.locator('h1', { hasText: title }).locator('visible=true')).toBeVisible()
        await expect(t.page.getByText(text).locator('visible=true').first()).toBeVisible()
        // The wording rule: "summary", never "minutes".
        expect(await t.page.locator('body').innerText()).not.toMatch(/(?<!within \d+ )minutes/i)
        // Nothing may push the page sideways, and nothing may log an error.
        const overflow = await t.page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
        expect(overflow).toBeLessThanOrEqual(0)
        await t.page.waitForTimeout(300)
        await t.page.screenshot({ path: join(SHOTS, `${file}-${theme}-${w}x${h}.png`) })
        expect(t.errors).toEqual([])
      })
    }
  }
}
