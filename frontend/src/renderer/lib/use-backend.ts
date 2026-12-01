import { useEffect, useState } from 'react'
import type { BackendState } from '../../shared/backend-state'

/** The local backend's state. Outside Electron (a plain browser, tests) there is none, so it is `off`. */
export function useBackend(): BackendState {
  const [state, setState] = useState<BackendState>(() => (window.tala ? { state: 'starting' } : { state: 'off' }))
  useEffect(() => {
    const tala = window.tala
    if (!tala) return
    let live = true
    let pushed = false
    const off = tala.onBackendState((next) => {
      pushed = true
      setState(next)
    })
    // A pushed change is newer than the first read, so it wins.
    void tala.backend().then((first) => live && !pushed && setState(first))
    return () => {
      live = false
      off()
    }
  }, [])
  return state
}
