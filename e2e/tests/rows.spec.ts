import { expect, test } from '@playwright/test'
import { launch } from './helpers'

// BUG (frontend-dev): the actions column is 128 px wide with 20 px padding, so "Write summary" (124 px) overflows
// into the padding and ends 16 px further right than "Retry". Remove test.fail when the two line up.
test.fail('Write summary and Retry end on the same right edge (1280 px)', async () => {
  const t = await launch('meetings', 'light', [1280, 800])
  try {
    const rights = await t.page.evaluate(() => [...document.querySelectorAll<HTMLElement>('tbody button:not([data-row-open])')].map((b) => Math.round(b.getBoundingClientRect().right)))
    expect(rights).toHaveLength(2)
    expect(Math.abs(rights[0] - rights[1])).toBeLessThanOrEqual(1)
  } finally {
    await t.app.close()
  }
})
