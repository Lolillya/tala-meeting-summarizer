import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BackendState } from '../../shared/backend-state'
import { useBackend } from './use-backend'

const ready: BackendState = { state: 'ready', baseUrl: 'http://127.0.0.1:1', token: 't' }

function fakeTala(first: Promise<BackendState>) {
  let push: (s: BackendState) => void = () => undefined
  const off = vi.fn()
  window.tala = {
    backend: () => first,
    onBackendState: (cb: (s: BackendState) => void) => {
      push = cb
      return off
    }
  } as unknown as NonNullable<Window['tala']>
  return { push: (s: BackendState) => push(s), off }
}

afterEach(() => {
  delete window.tala
})

describe('useBackend', () => {
  it('is off outside Electron', () => {
    expect(renderHook(() => useBackend()).result.current).toEqual({ state: 'off' })
  })

  it('starts as starting, then takes the first read', async () => {
    let resolve: (s: BackendState) => void = () => undefined
    fakeTala(new Promise((r) => (resolve = r)))
    const { result } = renderHook(() => useBackend())
    expect(result.current).toEqual({ state: 'starting' })
    await act(async () => resolve(ready))
    expect(result.current).toEqual(ready)
  })

  it('a push that arrives before the first read wins', async () => {
    let resolve: (s: BackendState) => void = () => undefined
    const t = fakeTala(new Promise((r) => (resolve = r)))
    const { result } = renderHook(() => useBackend())
    act(() => t.push({ state: 'failed', message: 'Nope.' }))
    await act(async () => resolve({ state: 'starting' }))
    expect(result.current).toEqual({ state: 'failed', message: 'Nope.' })
  })

  it('follows later pushes and unsubscribes on unmount', async () => {
    const t = fakeTala(Promise.resolve({ state: 'starting' }))
    const { result, unmount } = renderHook(() => useBackend())
    await act(async () => undefined)
    act(() => t.push(ready))
    expect(result.current).toEqual(ready)
    unmount()
    expect(t.off).toHaveBeenCalledOnce()
  })
})
