import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type Job, type ProcessingApi, type ProcessingEvent, type ProcessingMeeting, type TranscribeRequest } from '@api'

export type ProcessingLoad = 'loading' | 'ready' | 'offline' | 'missing'

const OFFLINE_MESSAGE = "Tala isn't answering. Try again in a moment."

/** One meeting's Processing screen: its details, the running job's live numbers, and the three things the user can press. */
export function useProcessing(api: ProcessingApi, meetingId: string) {
  const [meeting, setMeeting] = useState<ProcessingMeeting | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [load, setLoad] = useState<ProcessingLoad>('loading')
  const [reloads, setReloads] = useState(0)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const loadNo = useRef(0)

  // Reads the meeting, and its running job so a screen opened mid-way shows the real percentage at once.
  useEffect(() => {
    const counter = loadNo
    const mine = ++counter.current
    const stale = (): boolean => mine !== counter.current
    void (async () => {
      try {
        const next = await api.getMeeting(meetingId)
        const running = next.active_job_id ? await api.getJob(next.active_job_id).catch(() => null) : null
        if (stale()) return
        setMeeting(next)
        // An event that arrived while the job was loading is newer, so only fill the gap.
        setJob((current) => (next.active_job_id === null ? null : (current?.id === next.active_job_id ? current : running)))
        setLoad('ready')
      } catch (error) {
        if (stale()) return
        setLoad(error instanceof ApiError && error.status === 404 ? 'missing' : 'offline')
      }
    })()
    return () => {
      counter.current++
    }
  }, [api, meetingId, reloads])

  useEffect(
    () =>
      api.subscribe((event: ProcessingEvent) => {
        switch (event.type) {
          case 'job.progress':
            if (event.data.meeting_id === meetingId) setJob(event.data)
            break
          case 'job.done':
          case 'job.failed':
            if (event.data.meeting_id === meetingId) setReloads((n) => n + 1)
            break
          case 'meeting.updated':
            if (event.data.meeting_id === meetingId) setReloads((n) => n + 1)
            break
          case 'meeting.deleted':
            if (event.data.meeting_id === meetingId) setLoad('missing')
            break
        }
      }),
    [api, meetingId]
  )

  const reload = useCallback(() => {
    setLoad((l) => (l === 'offline' ? 'loading' : l))
    setReloads((n) => n + 1)
  }, [])

  /** Try again, Transcribe now and Use base model. Each is a press by the user on a failed transcription. */
  const transcribe = useCallback(
    async (request?: TranscribeRequest) => {
      if (busy) return
      setBusy(true)
      setActionError(null)
      try {
        await api.transcribe(meetingId, request)
        setReloads((n) => n + 1)
      } catch (error) {
        setActionError(error instanceof ApiError ? error.message : OFFLINE_MESSAGE)
      } finally {
        setBusy(false)
      }
    },
    [api, busy, meetingId]
  )

  /** Resolves to an error message, or `null` when the meeting is gone. The caller has already asked the user. */
  const remove = useCallback(async (): Promise<string | null> => {
    try {
      await api.deleteMeeting(meetingId)
      return null
    } catch (error) {
      return error instanceof ApiError ? error.message : OFFLINE_MESSAGE
    }
  }, [api, meetingId])

  return { meeting, job, load, busy, actionError, dismissActionError: () => setActionError(null), reload, transcribe, remove }
}
