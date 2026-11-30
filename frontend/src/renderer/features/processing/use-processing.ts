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
  // The backend announces meeting.deleted before it answers the delete, so that event does not mean "gone" yet.
  const deleting = useRef(false)
  const sawDeleted = useRef(false)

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
        setBusy(false)
      } catch (error) {
        if (stale()) return
        setLoad(error instanceof ApiError && error.status === 404 ? 'missing' : 'offline')
        setBusy(false)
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
            if (event.data.meeting_id !== meetingId) break
            if (deleting.current) sawDeleted.current = true
            else setLoad('missing')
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
        // Stays busy until the reload shows the new state, so the buttons can't be pressed in between.
        setReloads((n) => n + 1)
      } catch (error) {
        setActionError(error instanceof ApiError ? error.message : OFFLINE_MESSAGE)
        setBusy(false)
      }
    },
    [api, busy, meetingId]
  )

  /** Resolves to an error message, or `null` when the meeting is gone. The caller has already asked the user. */
  const remove = useCallback(async (): Promise<string | null> => {
    deleting.current = true
    sawDeleted.current = false
    try {
      await api.deleteMeeting(meetingId)
      return null
    } catch (error) {
      deleting.current = false
      // The meeting.deleted event came first, so the delete did happen even though its answer didn't: don't keep showing a meeting that is gone.
      if (sawDeleted.current) setLoad('missing')
      sawDeleted.current = false
      return error instanceof ApiError ? error.message : OFFLINE_MESSAGE
    }
  }, [api, meetingId])

  return { meeting, job, load, busy, actionError, dismissActionError: () => setActionError(null), reload, transcribe, remove }
}
