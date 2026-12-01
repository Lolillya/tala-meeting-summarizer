import { isFirstRunDone, markFirstRunDone } from './first-run'

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('First run gate', () => {
  it('shows on a first launch and not once it is finished', () => {
    expect(isFirstRunDone()).toBe(false)
    markFirstRunDone()
    expect(isFirstRunDone()).toBe(true)
  })

  it('keeps the flag in the frontend only, under its own key', () => {
    markFirstRunDone()
    expect(Object.keys(localStorage)).toEqual(['tala-first-run-done'])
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
