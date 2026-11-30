import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type Devices, type Job, type SettingsApi, type SettingsOptions, type Status } from '@api'
import type { Download } from './setup-model'

export type SetupLoad = 'loading' | 'ready' | 'offline'

function fromJob(job: Job): Download {
  if (job.state === 'done') return { state: 'ready' }
  if (job.state === 'failed') return { state: 'failed', message: job.error?.message ?? "Tala couldn't download the Whisper model. Try again." }
  return { state: 'running', percent: job.percent }
}

/** Ready and failed are where a download ends: a late progress report or an old snapshot never takes it back to running. */
const advance = (prev: Download, next: Download): Download => (prev.state === 'ready' || (prev.state === 'failed' && next.state === 'running') ? prev : next)

/** First run's "Check your setup": the devices, the key and the Whisper model, which downloads here once if it is missing. */
export function useSetupCheck(api: SettingsApi) {
  const [load, setLoad] = useState<SetupLoad>('loading')
  const [devices, setDevices] = useState<Devices | null>(null)
  const [status, setStatus] = useState<Status | null>(null)
  const [options, setOptions] = useState<SettingsOptions | null>(null)
  const [download, setDownload] = useState<Download>({ state: 'idle' })
  const [reloads, setReloads] = useState(0)
  const jobId = useRef<string | null>(null)
  // One token per effect run. A run is stale once its cleanup has run (a StrictMode re-run, a reload, unmount).
  const current = useRef<{ stale: boolean }>({ stale: true })

  const startDownload = useCallback(
    async (name: string, run: { stale: boolean }) => {
      const stale = (): boolean => run.stale
      try {
        const { job_id } = await api.downloadModel(name)
        if (stale()) return
        jobId.current = job_id
        // The model is already there.
        if (job_id === null) return setDownload({ state: 'ready' })
        // Events aren't replayed, so read where the job is now.
        const job = await api.getJob(job_id)
        if (!stale()) setDownload((prev) => advance(prev, fromJob(job)))
      } catch (error) {
        if (stale()) return
        setDownload({
          state: 'failed',
          message: error instanceof ApiError ? error.message : "Tala isn't responding, so the model can't download. Close Tala and open it again."
        })
      }
    },
    [api]
  )

  useEffect(() => {
    const run = { stale: false }
    current.current = run
    const stale = (): boolean => run.stale
    const stop = api.subscribeDownloads((event) => {
      if (jobId.current !== null && (event.type === 'job.progress' ? event.data.id : event.data.job_id) !== jobId.current) return
      if (event.type === 'job.progress') setDownload((prev) => advance(prev, fromJob(event.data)))
      else if (event.type === 'job.done') setDownload({ state: 'ready' })
      else setDownload((prev) => (prev.state === 'ready' ? prev : { state: 'failed', message: event.data.error.message }))
    })
    Promise.all([api.getDevices(), api.getStatus(), api.getOptions()]).then(
      ([d, s, o]) => {
        if (stale()) return
        setDevices(d)
        setStatus(s)
        setOptions(o)
        setLoad('ready')
        // Local and free: the model comes to this PC once, with no account and nothing uploaded.
        if (!s.whisper_model_ready) void startDownload(s.whisper_model, run)
      },
      () => {
        if (!stale()) setLoad('offline')
      }
    )
    return () => {
      run.stale = true
      stop()
    }
  }, [api, reloads, startDownload])

  const reload = useCallback(() => {
    jobId.current = null
    setLoad('loading')
    setDownload({ state: 'idle' })
    setReloads((n) => n + 1)
  }, [])

  const retryDownload = useCallback(() => {
    if (!status) return
    // The user asked again, so this is the one way back from failed to running.
    jobId.current = null
    setDownload({ state: 'running', percent: null })
    void startDownload(status.whisper_model, current.current)
  }, [status, startDownload])

  return { load, devices, status, options, download, reload, retryDownload }
}
