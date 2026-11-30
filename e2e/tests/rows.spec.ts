import { expect, test } from '@playwright/test'
import { launch } from './helpers'

test('Write summary and Retry end on the same right edge (1280 px)', async () => {
  const t = await launch('meetings', 'light', [1280, 800])
  try {
    const rights = await t.page.evaluate(() => [...document.querySelectorAll<HTMLElement>('tbody button:not([data-row-open])')].map((b) => Math.round(b.getBoundingClientRect().right)))
    expect(rights).toHaveLength(2)
    expect(Math.abs(rights[0] - rights[1])).toBeLessThanOrEqual(1)
  } finally {
    await t.app.close()
  }
})
