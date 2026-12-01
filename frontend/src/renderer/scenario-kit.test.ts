import { kit } from './scenario-kit'

describe('Scenario kit', () => {
  it('opens First run on a first launch, and for a first-run scenario even when finished, and never for another scenario', () => {
    expect(kit.showFirstRun(null, false)).toBe(true)
    expect(kit.showFirstRun(null, true)).toBe(false)
    expect(kit.showFirstRun('first-run-welcome', true)).toBe(true)
    expect(kit.showFirstRun('first-run-check-setup-downloading', true)).toBe(true)
    expect(kit.showFirstRun('ready', false)).toBe(false)
    expect(kit.showFirstRun('settings', false)).toBe(false)
  })
})
