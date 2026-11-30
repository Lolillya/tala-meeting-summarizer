import { isFirstRunDone, markFirstRunDone, shouldShowFirstRun } from './first-run'

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('First run gate', () => {
  it('shows on a first launch and not once it is finished', () => {
    expect(isFirstRunDone()).toBe(false)
    expect(shouldShowFirstRun(null, isFirstRunDone())).toBe(true)
    markFirstRunDone()
    expect(isFirstRunDone()).toBe(true)
    expect(shouldShowFirstRun(null, isFirstRunDone())).toBe(false)
  })

  it('keeps the flag in the frontend only, under its own key', () => {
    markFirstRunDone()
    expect(Object.keys(localStorage)).toEqual(['tala-first-run-done'])
  })

  it('opens for a first-run dev scenario even when finished, and never for another scenario', () => {
    expect(shouldShowFirstRun('first-run-welcome', true)).toBe(true)
    expect(shouldShowFirstRun('first-run-check-setup-downloading', true)).toBe(true)
    expect(shouldShowFirstRun('ready', false)).toBe(false)
    expect(shouldShowFirstRun('settings', false)).toBe(false)
  })

  it('still works when storage is blocked: First run shows again, nothing throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(() => markFirstRunDone()).not.toThrow()
    expect(isFirstRunDone()).toBe(false)
  })
})
