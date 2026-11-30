import { useCallback, useEffect, useRef, useState } from 'react'
import type { Settings, SettingsApi, SettingsOptions, SettingsPatch } from '@api'
import { saveErrors, validatePatch, type FieldErrors, type SettingsField } from './settings-model'

export type SettingsLoad = 'loading' | 'ready' | 'offline'

/** Settings: loads once, and saves each change on its own as soon as it is made. */
export function useSettings(api: SettingsApi) {
  const [load, setLoad] = useState<SettingsLoad>('loading')
  const [settings, setSettings] = useState<Settings | null>(null)
  const [options, setOptions] = useState<SettingsOptions | null>(null)
  // The newest meeting that is waiting for a summary, named in the Needs API key note.
  const [waitingTitle, setWaitingTitle] = useState<string | null>(null)
  const [errors, setErrors] = useState<FieldErrors>({})
  const [saved, setSaved] = useState(false)
  const [reloads, setReloads] = useState(0)
  // Saves go one after another, so a slow reply can't land after a newer one and put a stale value back.
  const queue = useRef<Promise<unknown>>(Promise.resolve())
  // The same change asked for twice in a row (Enter, then Tab) is one save. Only the save at the end of the queue can
  // be joined: A, then B, then A again must end on A, so the second A is a new save.
  const last = useRef<{ key: string; result: Promise<boolean> } | null>(null)

  useEffect(() => {
    let cancelled = false
    Promise.all([api.getSettings(), api.getOptions()]).then(
      async ([s, o]) => {
        // Only a missing key needs the name; a failure here just leaves the note without it.
        const title = s.api_key_set ? null : await api.newestWaitingTitle().catch(() => null)
        if (cancelled) return
        setSettings(s)
        setOptions(o)
        setWaitingTitle(title)
        setLoad('ready')
      },
      () => {
        if (!cancelled) setLoad('offline')
      }
    )
    return () => {
      cancelled = true
    }
  }, [api, reloads])

  const reload = useCallback(() => {
    setLoad('loading')
    setReloads((n) => n + 1)
  }, [])

  const clearError = useCallback((field: SettingsField) => setErrors((e) => (e[field] ? { ...e, [field]: undefined } : e)), [])

  /** Saves one change. A failed save changes nothing on screen except the reason; what the user typed stays. */
  const save = useCallback(
    (patch: SettingsPatch): Promise<boolean> => {
      const field = Object.keys(patch)[0] as SettingsField
      const run = async (): Promise<boolean> => {
        setSaved(false)
        const invalid = validatePatch(patch)
        if (Object.keys(invalid).length > 0) {
          setErrors((e) => ({ ...e, ...invalid }))
          return false
        }
        setErrors((e) => ({ ...e, [field]: undefined }))
        try {
          setSettings(await api.patchSettings(patch))
          setSaved(true)
          return true
        } catch (error) {
          setErrors((e) => ({ ...e, ...saveErrors(error, field) }))
          return false
        }
      }
      const key = JSON.stringify(patch)
      if (last.current?.key === key) return last.current.result
      // `run` never rejects, so the chain never breaks.
      const result = queue.current.then(run)
      queue.current = result
      last.current = { key, result }
      // Once it has settled there is nothing to join: a retry after a failure must really send.
      void result.then(() => {
        if (last.current?.result === result) last.current = null
      })
      return result
    },
    [api]
  )

  return { load, settings, options, waitingTitle, errors, saved, save, clearError, reload }
}
