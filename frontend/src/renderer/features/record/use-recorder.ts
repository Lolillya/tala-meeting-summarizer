import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, type ApiWarning, type Devices, type TalaApi, type TalaEvent } from '@api'
import { appendLevels, EMPTY_LANES, type Lanes, type Levels } from '@/lib/lanes'

export type Phase = 'idle' | 'starting' | 'recording' | 'stopping'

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

const EMPTY_FORM: RecordForm = { title: '', attendees: '', notes: '', consent: false }
const NO_LEVELS: Levels = { me: null, others: null }
const SOUNDCHECK_REPEAT_MS = 30_000
const NOTES_DEBOUNCE_MS = 1000

/** All of the Record screen's state and its calls to the API. Only the interface is used, never a client. */
export function useRecorder(api: TalaApi) {
  const [devices, setDevices] = useState<Devices | null>(null)
  const [offline, setOffline] = useState(false)
  const [form, setForm] = useState<RecordForm>(EMPTY_FORM)
  const [phase, setPhase] = useState<Phase>('idle')
  const [session, setSession] = useState<Session | null>(null)
  const [warnings, setWarnings] = useState<ApiWarning[]>([])
  const [startError, setStartError] = useState<ApiError | null>(null)
  const [levels, setLevels] = useState<Levels>(NO_LEVELS)
  const [lanes, setLanes] = useState<Lanes>(EMPTY_LANES)
  const [heardOthers, setHeardOthers] = useState(false)
  const [saved, setSaved] = useState(false)
  const [now, setNow] = useState(() => Date.now())
  const [stoppedAfterS, setStoppedAfterS] = useState(0)

  const sessionRef = useRef<Session | null>(null)
  const savedNotes = useRef('')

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
      if (!cancelled) await refreshDevices()
    })()
    return () => {
      cancelled = true
    }
  }, [api, begin, refreshDevices])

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
          break
        }
        case 'recording.stopped':
          sessionRef.current = null
          setSession(null)
          setPhase('idle')
          setForm(EMPTY_FORM)
          setLevels(NO_LEVELS)
          setLanes(EMPTY_LANES)
          setWarnings([])
          setSaved(true)
          void refreshDevices()
          break
        default:
          break
      }
    }
    return api.subscribe(onEvent)
  }, [api, refreshDevices])

  // The sound check runs while the Record screen is idle and stops when it isn't.
  const checking = phase === 'idle' && devices !== null && !offline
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
    const id = setTimeout(() => {
      const notes = form.notes
      void api.patchMeeting(session.meetingId, { notes }).then(() => (savedNotes.current = notes), () => undefined)
    }, NOTES_DEBOUNCE_MS)
    return () => clearTimeout(id)
  }, [api, session, form.notes])

  const update = useCallback((patch: Partial<RecordForm>) => {
    setForm((f) => ({ ...f, ...patch }))
    if ('consent' in patch) setSaved(false)
  }, [])

  const start = useCallback(async () => {
    // Consent gates every start. The button is disabled without it, and this is the second lock.
    if (!form.consent || phase !== 'idle') return
    setPhase('starting')
    setStartError(null)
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
    try {
      const r = await api.stopRecording()
      setStoppedAfterS(r.duration_s)
      setLevels(NO_LEVELS)
      setPhase((p) => (p === 'recording' ? 'stopping' : p))
    } catch (error) {
      if (error instanceof ApiError) setStartError(error)
      else setOffline(true)
    }
  }, [api])

  const elapsedS = phase === 'recording' ? Math.max(0, (now - Date.parse(session?.startedAt ?? '')) / 1000) : stoppedAfterS

  return {
    devices,
    offline,
    form,
    phase,
    session,
    warnings,
    startError,
    levels,
    lanes,
    heardOthers,
    saved,
    elapsedS,
    update,
    start,
    stop,
    refreshDevices
  }
}
