import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { launch, SHOTS, type Launched } from './helpers'

mkdirSync(SHOTS, { recursive: true })
let t: Launched
test.afterEach(async () => {
  await t?.app.close().catch(() => undefined)
})

// Each Processing scenario with the design frame it is compared with (docs/designs/<theme>/<file>.png).
const FRAMES = [
  ['processing-transcribing', 'processing-transcribing', /Transcribing 60%/],
  ['processing-transcribing-disk-full', 'processing-transcribing-disk-full', /Recording stopped because the disk is full/],
  ['processing-writing-summary', 'processing-writing-summary', /Writing summary/],
  ['processing-failed', 'processing-transcription-failed', /Couldn't transcribe computer audio/],
  ['processing-failed-silent', 'processing-transcription-failed-silent-recording', /No sound on your mic/],
  ['processing-failed-no-speech', 'processing-transcription-failed-no-speech', /No speech on computer audio/],
  ['processing-failed-recording-interrupted', 'processing-transcription-failed-recording-interrupted', /Recording stopped early/],
  ['processing-failed-transcription-interrupted', 'processing-transcription-failed-transcription-interrupted', /Couldn't finish computer audio/]
] as const

const SIZES: [number, number][] = [
  [1280, 800],
  [960, 600]
]

for (const [scenario, file, text] of FRAMES) {
  for (const theme of ['light', 'dark'] as const) {
    for (const [w, h] of SIZES) {
      test(`${scenario} · ${theme} · ${w}x${h}`, async () => {
        t = await launch(scenario, theme, [w, h])
        await expect(t.page.getByRole('heading', { level: 1, name: 'Budget check-in' })).toBeVisible()
        await expect(t.page.getByText(text).first()).toBeVisible()
        // Nothing may push the page sideways, and nothing may log an error.
        const overflow = await t.page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
        expect(overflow).toBeLessThanOrEqual(0)
        await t.page.screenshot({ path: join(SHOTS, `${file}-${theme}-${w}x${h}.png`) })
        expect(t.errors).toEqual([])
      })
    }
  }
}

test('Try again on a failed transcription starts it again and ends on the Meeting screen at Transcript ready, with no summary written', async () => {
  t = await launch('processing-failed')
  await t.page.getByRole('button', { name: 'Try again' }).click()
  await expect(t.page.getByText(/Transcribing/).first()).toBeVisible()
  await expect(t.page.getByRole('button', { name: 'Generate summary' })).toBeVisible({ timeout: 20_000 })
  await expect(t.page.getByRole('status', { name: 'Meeting status' })).toHaveText(/Transcript ready/)
  await expect(t.page.getByText(/Writing summary/)).toHaveCount(0)
})

test('Stop on the Record screen opens Processing for that meeting, transcribing from the start', async () => {
  t = await launch('recording')
  await t.page.getByRole('button', { name: 'Stop recording' }).click()
  await expect(t.page.getByRole('heading', { level: 1, name: 'Budget check-in' })).toBeVisible({ timeout: 10_000 })
  await expect(t.page.getByRole('status').filter({ hasText: /Transcribing/ })).toBeVisible()
  await expect(t.page.getByRole('navigation').getByRole('button', { name: 'Meetings' })).toHaveAttribute('aria-current', 'page')
  expect(t.errors).toEqual([])
})

test('A Meetings row in a processing state opens Processing, and a finished one opens the Meeting screen', async () => {
  t = await launch('meetings')
  await t.page.getByRole('button', { name: 'Budget check-in' }).click()
  await expect(t.page.getByText('Writing summary').first()).toBeVisible()
  await expect(t.page.getByRole('button', { name: 'Back to meetings' })).toBeVisible()
  await t.page.getByRole('button', { name: 'Back to meetings' }).click()
  await t.page.getByRole('button', { name: 'Sprint planning' }).click()
  await expect(t.page.getByRole('heading', { level: 1, name: 'Sprint planning' })).toBeVisible()
  await expect(t.page.getByRole('status', { name: 'Meeting status' })).toHaveText(/Done/)
})
