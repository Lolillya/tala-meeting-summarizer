import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, type MeetingListItem, type MeetingsApi, type MeetingStatus } from '@api'

const SEARCH_DEBOUNCE_MS = 250

/** The Meetings list: fetch, search, live refresh, and the row actions. */
export function useMeetings(api: MeetingsApi, initialQuery = '') {
  const [query, setQuery] = useState(initialQuery)
  const [fetched, setFetched] = useState<MeetingListItem[] | null>(null)
  // Meetings whose summary was just requested, with the status they had. They show as writing a summary
  // until the list says something else, so Write summary can't be pressed a second time.
  const [requested, setRequested] = useState<ReadonlyMap<string, MeetingStatus>>(new Map())
  const [offline, setOffline] = useState(false)
  const [reloads, setReloads] = useState(0)
  const [actionError, setActionError] = useState<string | null>(null)
  const fetchedQuery = useRef(initialQuery)

  // Only typing waits a moment. The first fetch and a refresh (reload, meeting.updated) go at once.
  useEffect(() => {
    let cancelled = false
    const wait = query === fetchedQuery.current ? 0 : SEARCH_DEBOUNCE_MS
    const id = setTimeout(() => {
      fetchedQuery.current = query
      api.listMeetings({ q: query.trim() || undefined }).then(
        (list) => {
          if (cancelled) return
          setFetched(list)
          setOffline(false)
          setRequested((r) => {
            const stillWaiting = new Map([...r].filter(([meetingId, was]) => list.find((m) => m.id === meetingId)?.status === was))
            return stillWaiting.size === r.size ? r : stillWaiting
          })
        },
        () => {
          if (!cancelled) setOffline(true)
        }
      )
    }, wait)
    return () => {
      cancelled = true
      clearTimeout(id)
    }
  }, [api, query, reloads])

  // The backend says a meeting changed: fetch the list again.
  useEffect(() => api.subscribeMeetings(() => setReloads((n) => n + 1)), [api])

  const reload = useCallback(() => setReloads((n) => n + 1), [])

  /** Write summary and Retry. The press is the user's decision; nothing here starts a summary by itself. */
  const requestSummary = useCallback(
    async (id: string) => {
      const row = fetched?.find((m) => m.id === id)
      if (!row || requested.has(id)) return
      setActionError(null)
      // Show the row as writing at once, so a second press has no button to land on.
      setRequested((r) => new Map(r).set(id, row.status))
      try {
        await api.requestSummary(id)
        setReloads((n) => n + 1)
      } catch (error) {
        setRequested((r) => {
          const next = new Map(r)
          next.delete(id)
          return next
        })
        setActionError(error instanceof ApiError ? error.message : "Tala isn't answering. Try again in a moment.")
      }
    },
    [api, fetched, requested]
  )

  const items = useMemo(() => fetched?.map((m) => (requested.has(m.id) ? { ...m, status: 'writing_summary' as const } : m)) ?? null, [fetched, requested])

  return { query, setQuery, items, offline, actionError, dismissActionError: () => setActionError(null), reload, requestSummary }
}
