import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type Devices, type Job, type SettingsApi, type SettingsOptions, type Status } from '@api'
import type { Download } from './setup-model'

export type SetupLoad = 'loading' | 'ready' | 'offline'

function fromJob(job: Job): Download {
  if (job.state === 'done') return { state: 'ready' }
  if (job.state === 'failed') return { state: 'failed', message: job.error?.message ?? "Tala couldn't download the Whisper model. Try again." }
  return { state: 'running', percent: job.percent }
}

/** First run's "Check your setup": the devices, the key and the Whisper model, which downloads here once if it is missing. */
export function useSetupCheck(api: SettingsApi) {
  const [load, setLoad] = useState<SetupLoad>('loading')
  const [devices, setDevices] = useState<Devices | null>(null)
  const [status, setStatus] = useState<Status | null>(null)
  const [options, setOptions] = useState<SettingsOptions | null>(null)
  const [download, setDownload] = useState<Download>({ state: 'idle' })
  const [reloads, setReloads] = useState(0)
  const jobId = useRef<string | null>(null)
  const alive = useRef(true)

  const startDownload = useCallback(
    async (name: string) => {
      try {
        const { job_id } = await api.downloadModel(name)
        if (!alive.current) return
        jobId.current = job_id
        // The model is already there.
        if (job_id === null) return setDownload({ state: 'ready' })
        // Events aren't replayed, so read where the job is now.
        const job = await api.getJob(job_id)
        if (alive.current) setDownload(fromJob(job))
      } catch (error) {
        if (!alive.current) return
        setDownload({
          state: 'failed',
          message: error instanceof ApiError ? error.message : "Tala isn't responding, so the model can't download. Close Tala and open it again."
        })
      }
    },
    [api]
  )

  useEffect(() => {
    alive.current = true
    const stop = api.subscribeDownloads((event) => {
      if (jobId.current !== null && (event.type === 'job.progress' ? event.data.id : event.data.job_id) !== jobId.current) return
      if (event.type === 'job.progress') setDownload(fromJob(event.data))
      else if (event.type === 'job.done') setDownload({ state: 'ready' })
      else setDownload({ state: 'failed', message: event.data.error.message })
    })
    Promise.all([api.getDevices(), api.getStatus(), api.getOptions()]).then(
      ([d, s, o]) => {
        if (!alive.current) return
        setDevices(d)
        setStatus(s)
        setOptions(o)
        setLoad('ready')
        // Local and free: the model comes to this PC once, with no account and nothing uploaded.
        if (!s.whisper_model_ready) void startDownload(s.whisper_model)
      },
      () => {
        if (alive.current) setLoad('offline')
      }
    )
    return () => {
      alive.current = false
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
    setDownload({ state: 'running', percent: null })
    void startDownload(status.whisper_model)
  }, [status, startDownload])

  return { load, devices, status, options, download, reload, retryDownload }
}
