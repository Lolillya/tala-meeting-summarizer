import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type ApiWarning, type Devices, type TalaApi, type TalaEvent } from '@api'
import { appendLevels, EMPTY_LANES, type Lanes, type Levels } from '@/lib/lanes'

// 'loading' lasts until the backend says whether a recording is already running.
export type Phase = 'loading' | 'idle' | 'starting' | 'recording' | 'stopping'

export interface Session {
  meetingId: string
  title: string
  attendees: string
  startedAt: string
  consentAt: string
}

export interface RecordForm {
  title: string
  attendees: string
  notes: string
  consent: boolean
}

/** Where the recording went when it ended: the meeting to follow, and whether the disk filled up. */
export type StopReason = Extract<TalaEvent, { type: 'recording.stopped' }>['data']['reason']
/** `navigate` is false when another screen is open: the app should remember the stop but not move the user. */
export type StoppedHandler = (meetingId: string, reason: StopReason, options: { navigate: boolean }) => void

const EMPTY_FORM: RecordForm = { title: '', attendees: '', notes: '', consent: false }
const NO_LEVELS: Levels = { me: null, others: null }
const SOUNDCHECK_REPEAT_MS = 30_000
const NOTES_DEBOUNCE_MS = 1000

/** All of the Record screen's state and its calls to the API. Only the interface is used, never a client. */
/** `active` is false while another screen is open: the sound check stops, and the recording state stays. */
/** `onStopped` is called once the audio is saved and the screen has gone back to Ready, with `navigate` true only while this screen is the one open. */
export function useRecorder(api: TalaApi, active = true, onStopped?: StoppedHandler) {
  const [devices, setDevices] = useState<Devices | null>(null)
  const [offline, setOffline] = useState(false)
  const [form, setForm] = useState<RecordForm>(EMPTY_FORM)
  const [phase, setPhase] = useState<Phase>('loading')
  const [session, setSession] = useState<Session | null>(null)
  const [warnings, setWarnings] = useState<ApiWarning[]>([])
  const [startError, setStartError] = useState<ApiError | null>(null)
  // A failed Stop: an ApiError, or 'offline' when Tala didn't answer. Shown on the Recording view only.
  const [stopError, setStopError] = useState<ApiError | 'offline' | null>(null)
  const [notesError, setNotesError] = useState(false)
  // recording.stopped has arrived: the audio is saved, even if the last notes are not yet.
  const [audioSaved, setAudioSaved] = useState(false)
  const [levels, setLevels] = useState<Levels>(NO_LEVELS)
  const [lanes, setLanes] = useState<Lanes>(EMPTY_LANES)
  const [heardOthers, setHeardOthers] = useState(false)
  const [saved, setSaved] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const [stoppedAfterS, setStoppedAfterS] = useState(0)

  const sessionRef = useRef<Session | null>(null)
  const savedNotes = useRef('')
  const notesRef = useRef('')
  const stopInFlight = useRef(false)
  const stoppedReason = useRef<StopReason>('user')
  const stoppedHandler = useRef(onStopped)
  const activeRef = useRef(active)
  // Meetings whose recording.stopped has arrived, so a late start response can't bring them back.
  const stoppedMeetings = useRef(new Set<string>())

  // The latest props, for callbacks that must not change when they do.
  useEffect(() => {
    stoppedHandler.current = onStopped
    activeRef.current = active
  })

  const refreshDevices = useCallback(async () => {
    try {
      setDevices(await api.getDevices())
      setOffline(false)
    } catch (error) {
      // An ApiError means the backend answered; anything else means it isn't there.
      if (!(error instanceof ApiError)) setOffline(true)
    }
  }, [api])

  const begin = useCallback((next: Session, nextPhase: Phase, nextWarnings: ApiWarning[], notes: string) => {
    if (stoppedMeetings.current.has(next.meetingId)) return
    stopInFlight.current = nextPhase === 'stopping'
    setAudioSaved(false)
    sessionRef.current = next
    savedNotes.current = notes
    setSession(next)
    setWarnings(nextWarnings)
    setLevels(NO_LEVELS)
    setLanes(EMPTY_LANES)
    setPhase(nextPhase)
  }, [])

  // On open: pick up a recording that is already running, and check the devices.
  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const current = await api.getCurrentRecording()
        if (current && !cancelled) {
          const meeting = await api.getMeeting(current.meeting_id)
          if (cancelled) return
          notesRef.current = meeting.notes
          setForm((f) => ({ ...f, notes: meeting.notes }))
          setStoppedAfterS(current.elapsed_s)
          begin(
            {
              meetingId: meeting.id,
              title: meeting.title,
              attendees: meeting.attendees,
              startedAt: current.started_at,
              consentAt: meeting.consent_confirmed_at
            },
            current.state,
            current.warnings,
            meeting.notes
          )
        }
      } catch {
        if (!cancelled) setOffline(true)
      }
      if (!cancelled) setPhase((p) => (p === 'loading' ? 'idle' : p))
      if (!cancelled) await refreshDevices()
    })()
    return () => {
      cancelled = true
    }
  }, [api, begin, refreshDevices])

  // Saves the latest notes now. Resolves false (and flags notesError) when the save fails; the text stays.
  const saveNotes = useCallback(async (): Promise<boolean> => {
    const active = sessionRef.current
    const notes = notesRef.current
    if (!active || notes === savedNotes.current) return true
    try {
      await api.patchMeeting(active.meetingId, { notes })
      savedNotes.current = notes
      setNotesError(false)
      return true
    } catch {
      setNotesError(true)
      return false
    }
  }, [api])

  // Goes back to Ready, but only once the last notes are saved, so no text is lost.
  const finish = useCallback(async (): Promise<void> => {
    if (!(await saveNotes())) return
    const finishedId = sessionRef.current?.meetingId
    sessionRef.current = null
    notesRef.current = ''
    setSession(null)
    setPhase('idle')
    setForm(EMPTY_FORM)
    setLevels(NO_LEVELS)
    setLanes(EMPTY_LANES)
    setWarnings([])
    setStopError(null)
    setAudioSaved(false)
    setSaved(true)
    void refreshDevices()
    if (finishedId) stoppedHandler.current?.(finishedId, stoppedReason.current, { navigate: activeRef.current })
  }, [refreshDevices, saveNotes])

  // Live events.
  useEffect(() => {
    const onEvent = (event: TalaEvent): void => {
      switch (event.type) {
        case 'audio.levels': {
          const { me, others } = event.data
          setLevels({ me, others })
          if (event.data.source === 'soundcheck' && others !== null && others > 0.1) setHeardOthers(true)
          const active = sessionRef.current
          if (event.data.source === 'recording' && active) {
            const seconds = (Date.now() - Date.parse(active.startedAt)) / 1000
            setLanes((l) => appendLevels(l, seconds, { me, others }))
          }
          break
        }
        case 'recording.warning':
          setWarnings((w) => (w.some((x) => x.code === event.data.warning.code) ? w : [...w, event.data.warning]))
          break
        case 'recording.stopping': {
          const active = sessionRef.current
          if (active) setStoppedAfterS(Math.round((Date.now() - Date.parse(active.startedAt)) / 1000))
          setLevels(NO_LEVELS)
          setPhase('stopping')
          void saveNotes()
          break
        }
        case 'recording.stopped':
          stoppedMeetings.current.add(event.data.meeting_id)
          stoppedReason.current = event.data.reason
          setAudioSaved(true)
          void finish()
          break
        default:
          break
      }
    }
    return api.subscribe(onEvent)
  }, [api, finish, saveNotes])

  // The sound check runs while the Record screen is idle and stops when it isn't.
  const checking = active && phase === 'idle' && devices !== null && !offline
  useEffect(() => {
    if (!checking) return
    const keepAlive = (): void => void api.startSoundcheck().catch(() => undefined)
    keepAlive()
    const id = setInterval(keepAlive, SOUNDCHECK_REPEAT_MS)
    return () => {
      clearInterval(id)
      void api.stopSoundcheck().catch(() => undefined)
    }
  }, [api, checking])

  // The timer counts from the start time the backend gave, so it never drifts.
  useEffect(() => {
    if (phase !== 'recording') return
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [phase])

  // Notes typed during the meeting are saved about a second after the last key.
  useEffect(() => {
    if (!session || form.notes === savedNotes.current) return
    const id = setTimeout(() => void saveNotes(), NOTES_DEBOUNCE_MS)
    return () => clearTimeout(id)
  }, [session, form.notes, saveNotes])

  const update = useCallback((patch: Partial<RecordForm>) => {
    if (patch.notes !== undefined) notesRef.current = patch.notes
    setForm((f) => ({ ...f, ...patch }))
    if ('consent' in patch) setSaved(false)
  }, [])

  const start = useCallback(async () => {
    // Consent gates every start. The button is disabled without it, and this is the second lock.
    if (!form.consent || phase !== 'idle') return
    notesRef.current = form.notes
    setPhase('starting')
    setStartError(null)
    setStopError(null)
    setSaved(false)
    try {
      const r = await api.startRecording({
        title: form.title,
        attendees: form.attendees,
        notes: form.notes,
        consent_confirmed: true
      })
      begin(
        {
          meetingId: r.meeting_id,
          title: form.title.trim() || 'Meeting',
          attendees: form.attendees,
          startedAt: r.started_at,
          consentAt: r.consent_confirmed_at
        },
        'recording',
        r.warnings,
        form.notes
      )
    } catch (error) {
      setPhase('idle')
      if (error instanceof ApiError) {
        setStartError(error)
        if (error.code === 'MICROPHONE_BLOCKED') void refreshDevices()
      } else {
        setOffline(true)
      }
    }
  }, [api, begin, form, phase, refreshDevices])

  const stop = useCallback(async () => {
    // A second click while the first Stop is on its way does nothing.
    if (stopInFlight.current) return
    stopInFlight.current = true
    setStopError(null)
    const notesSaved = saveNotes()
    try {
      const r = await api.stopRecording()
      setStoppedAfterS(r.duration_s)
      setLevels(NO_LEVELS)
      setPhase((p) => (p === 'recording' ? 'stopping' : p))
    } catch (error) {
      stopInFlight.current = false
      setStopError(error instanceof ApiError ? error : 'offline')
    }
    await notesSaved
  }, [api, saveNotes])

  // Try again on the notes alert: save, and leave for Ready if the recording has already stopped.
  const retryNotes = useCallback(async () => {
    if (stoppedMeetings.current.has(sessionRef.current?.meetingId ?? '')) await finish()
    else await saveNotes()
  }, [finish, saveNotes])

  // The notes keep failing to save: leave anyway. The user has been offered a copy first.
  const discardNotes = useCallback(async () => {
    savedNotes.current = notesRef.current
    setNotesError(false)
    await finish()
  }, [finish])

  const elapsedS = phase === 'recording' ? Math.max(0, (now - Date.parse(session?.startedAt ?? '')) / 1000) : stoppedAfterS

  return {
    devices,
    offline,
    form,
    phase,
    session,
    warnings,
    startError,
    stopError,
    notesError,
    audioSaved,
    levels,
    lanes,
    heardOthers,
    saved,
    elapsedS,
    update,
    start,
    stop,
    retryNotes,
    discardNotes,
    refreshDevices
  }
}
