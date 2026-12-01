import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type ExportChoice, type MeetingApi, type MeetingDetail, type MeetingEditPatch, type MeetingEvent, type MeetingSettings, type TranscriptSegment } from '@api'
import { hasTranscript, transcriptText } from './meeting-model'

export type MeetingLoad = 'loading' | 'ready' | 'offline' | 'missing'
export type TranscriptLoad = 'loading' | 'ready' | 'error'

/** A line under the header that says what an action did, or why it didn't work. */
export interface Notice {
  tone: 'ok' | 'error'
  text: string
}

/** A summary request the backend refused. The screen shows it above the summary. */
export interface SummaryError {
  code: string
  message: string
}

const OFFLINE_MESSAGE = "Tala isn't answering. Try again in a moment."
const messageOf = (error: unknown): string => (error instanceof ApiError ? error.message : OFFLINE_MESSAGE)
// Electron main answers file and folder work with its own plain message (not an ApiError), so show it as it is.
const fileMessage = (error: unknown): string => (error instanceof Error && error.message ? error.message : "Tala couldn't do that. Try again.")
/** No doubled "Tala couldn't ..." when main's message already says it. */
const exportFailure = (message: string): string => (message.startsWith('Tala') ? message : `Tala couldn't export this meeting. ${message}`)

/** One meeting's screen: its details and transcript, the live events, and everything the user can press. */
export function useMeeting(api: MeetingApi, meetingId: string) {
  const [meeting, setMeeting] = useState<MeetingDetail | null>(null)
  const [load, setLoad] = useState<MeetingLoad>('loading')
  const [reloads, setReloads] = useState(0)
  const [segments, setSegments] = useState<TranscriptSegment[]>([])
  const [transcriptLoad, setTranscriptLoad] = useState<TranscriptLoad>('loading')
  const [transcriptTries, setTranscriptTries] = useState(0)
  const [settings, setSettings] = useState<MeetingSettings | null>(null)
  const [busy, setBusy] = useState(false)
  const [summaryError, setSummaryError] = useState<SummaryError | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)
  const loadNo = useRef(0)
  // The backend announces meeting.deleted before it answers the delete, so that event does not mean "gone" yet.
  const deleting = useRef(false)
  const sawDeleted = useRef(false)
  // A second press before the screen has re-drawn must not start a second summary.
  const asking = useRef(false)
  const readable = meeting ? hasTranscript(meeting.status) : false

  useEffect(() => {
    const counter = loadNo
    const mine = ++counter.current
    void (async () => {
      try {
        const next = await api.getMeeting(meetingId)
        if (mine !== counter.current) return
        setMeeting(next)
        setLoad('ready')
      } catch (error) {
        if (mine !== counter.current) return
        setLoad(error instanceof ApiError && error.status === 404 ? 'missing' : 'offline')
      }
    })()
    return () => {
      counter.current++
    }
  }, [api, meetingId, reloads])

  // The transcript feeds the Who talked lanes, the Transcript tab and Copy transcript. It exists from Transcript ready on.
  useEffect(() => {
    if (!readable) return
    let cancelled = false
    api.getTranscript(meetingId).then(
      (t) => {
        if (cancelled) return
        setSegments(t.segments)
        setTranscriptLoad('ready')
      },
      () => {
        if (!cancelled) setTranscriptLoad('error')
      }
    )
    return () => {
      cancelled = true
    }
  }, [api, meetingId, readable, transcriptTries])

  useEffect(() => {
    let cancelled = false
    api.getSettings().then(
      (s) => {
        if (!cancelled) setSettings(s)
      },
      // Without Settings the screen still works: nobody is marked "(you)" and the model line is left out.
      () => undefined
    )
    return () => {
      cancelled = true
    }
  }, [api])

  useEffect(
    () =>
      api.subscribe((event: MeetingEvent) => {
        if (!('meeting_id' in event.data) || event.data.meeting_id !== meetingId) return
        if (event.type === 'meeting.deleted') {
          if (deleting.current) sawDeleted.current = true
          else setLoad('missing')
        } else if (event.type === 'meeting.updated' || event.type === 'job.done' || event.type === 'job.failed') {
          setReloads((n) => n + 1)
        }
      }),
    [api, meetingId]
  )

  const reload = useCallback(() => {
    setLoad((l) => (l === 'offline' ? 'loading' : l))
    setReloads((n) => n + 1)
  }, [])
  const retryTranscript = useCallback(() => {
    setTranscriptLoad('loading')
    setTranscriptTries((n) => n + 1)
  }, [])

  /**
   * Generate summary, Try again and Regenerate summary. Each is a press by the user: nothing else calls this.
   * Resolves to `true` when Tala started writing, so the screen can show Writing summary.
   */
  const requestSummary = useCallback(async (): Promise<boolean> => {
    if (asking.current) return false
    asking.current = true
    setBusy(true)
    setSummaryError(null)
    try {
      await api.requestSummary(meetingId)
      // Stays busy: the screen moves on to Writing summary, and a second press has nothing to land on.
      return true
    } catch (error) {
      setSummaryError(error instanceof ApiError ? { code: error.code, message: error.message } : { code: 'OFFLINE', message: OFFLINE_MESSAGE })
      asking.current = false
      setBusy(false)
      return false
    }
  }, [api, meetingId])

  /** Resolves to an error message to show in the dialog, or `null` when the details are saved. */
  const saveDetails = useCallback(
    async (patch: MeetingEditPatch): Promise<string | null> => {
      try {
        setMeeting(await api.patchMeeting(meetingId, patch))
        return null
      } catch (error) {
        return messageOf(error)
      }
    },
    [api, meetingId]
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
      // The meeting.deleted event came first, so the delete happened even though the answer didn't: don't show a meeting that is gone.
      if (sawDeleted.current) setLoad('missing')
      sawDeleted.current = false
      return messageOf(error)
    }
  }, [api, meetingId])

  const exportAs = useCallback(
    async (choice: ExportChoice) => {
      try {
        const saved = await api.exportMeeting(meetingId, choice)
        if (saved) setNotice({ tone: 'ok', text: `Saved ${saved.file_name}` })
      } catch (error) {
        setNotice({ tone: 'error', text: exportFailure(fileMessage(error)) })
      }
    },
    [api, meetingId]
  )

  const saveToFolder = useCallback(async () => {
    try {
      const saved = await api.saveExportToFolder(meetingId)
      const names = saved.files.map((f) => f.name)
      setNotice({ tone: 'ok', text: `Saved ${names.join(' and ')} in the meeting folder` })
      setReloads((n) => n + 1)
    } catch (error) {
      setNotice({ tone: 'error', text: `Tala couldn't save to the meeting folder. ${messageOf(error)}` })
    }
  }, [api, meetingId])

  const openFolder = useCallback(async () => {
    try {
      await api.openFolder(meetingId)
    } catch (error) {
      setNotice({ tone: 'error', text: fileMessage(error) })
    }
  }, [api, meetingId])

  const copy = useCallback(
    async (what: 'summary' | 'transcript') => {
      const text = what === 'summary' ? meeting?.summary_markdown : transcriptText(segments)
      if (!text) return
      try {
        await navigator.clipboard.writeText(text)
        setNotice({ tone: 'ok', text: what === 'summary' ? 'Summary copied' : 'Transcript copied' })
      } catch {
        setNotice({ tone: 'error', text: "Tala couldn't copy to the clipboard. Try again." })
      }
    },
    [meeting, segments]
  )

  return {
    meeting,
    load,
    segments,
    transcriptLoad,
    settings,
    busy,
    summaryError,
    dismissSummaryError: () => setSummaryError(null),
    notice,
    dismissNotice: () => setNotice(null),
    reload,
    retryTranscript,
    requestSummary,
    saveDetails,
    remove,
    exportAs,
    saveToFolder,
    openFolder,
    copy
  }
}
