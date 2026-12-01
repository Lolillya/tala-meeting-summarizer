import type { ProcessingEvent } from '../processing-types'
import type { TalaEvent } from '../types'
import type { Http } from './client'

/** Everything `GET /events` can send that the screens use. `ping` and unknown events are dropped. */
export type StreamEvent = TalaEvent | ProcessingEvent

export interface SseMessage {
  event: string
  data: string
}

const LINE_END = /\r\n|\n|\r/

/** A small SSE reader (WHATWG rules): LF, CRLF or CR line ends, `:` comment lines, multi-line `data`, any chunk size. */
export function createSseParser(onMessage: (message: SseMessage) => void): { push(chunk: string): void } {
  let buffer = ''
  let event = ''
  let data: string[] = []

  const line = (text: string): void => {
    if (text === '') {
      // Contract §5: a message with an empty event name is ignored.
      if (event !== '') onMessage({ event, data: data.join('\n') })
      event = ''
      data = []
      return
    }
    if (text.startsWith(':')) return
    const colon = text.indexOf(':')
    const field = colon === -1 ? text : text.slice(0, colon)
    const value = colon === -1 ? '' : text.slice(colon + 1).replace(/^ /, '')
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }

  return {
    push(chunk) {
      buffer += chunk
      for (;;) {
        const m = LINE_END.exec(buffer)
        if (!m) return
        // A CR at the very end may be half of a CRLF: wait for the next chunk.
        if (m[0] === '\r' && m.index === buffer.length - 1) return
        const text = buffer.slice(0, m.index)
        buffer = buffer.slice(m.index + m[0].length)
        line(text)
      }
    }
  }
}

const KNOWN = new Set<string>([
  'audio.levels',
  'soundcheck.stopped',
  'recording.started',
  'recording.warning',
  'recording.stopping',
  'recording.stopped',
  'job.progress',
  'job.done',
  'job.failed',
  'meeting.updated',
  'meeting.deleted'
])

export interface EventStream {
  subscribe(listener: (event: StreamEvent) => void): () => void
  /** Called after the stream comes back from a drop. Events aren't replayed, so the caller refetches (contract §5). */
  onReconnect(callback: () => void): () => void
  /** Hands an event to the listeners (used to replay what a reconnect found). */
  emit(event: StreamEvent): void
  close(): void
}

export interface StreamOptions {
  /** First wait before a reconnect, doubling up to `maxDelayMs`. */
  minDelayMs?: number
  maxDelayMs?: number
  /** No bytes for this long (the backend pings every 15 s) means the connection is dead, as after sleep. */
  idleMs?: number
}

/** The app's one `GET /events` connection. Every client subscribes here; none opens its own stream. */
export function createEventStream(http: Pick<Http, 'open'>, { minDelayMs = 1000, maxDelayMs = 5000, idleMs = 45_000 }: StreamOptions = {}): EventStream {
  const listeners = new Set<(event: StreamEvent) => void>()
  const reconnects = new Set<() => void>()
  let closed = false
  let current: AbortController | null = null
  let wake: (() => void) | null = null

  const dispatch = (event: StreamEvent): void => {
    for (const l of [...listeners]) {
      try {
        l(event)
      } catch {
        // One broken listener must not stop the others.
      }
    }
  }

  const onMessage = ({ event, data }: SseMessage): void => {
    if (!KNOWN.has(event)) return
    try {
      dispatch({ type: event, data: JSON.parse(data) } as StreamEvent)
    } catch {
      // Not JSON: ignore the message.
    }
  }

  async function read(reader: ReadableStreamDefaultReader<Uint8Array>, rearm: () => void): Promise<void> {
    const decoder = new TextDecoder()
    // A new parser per connection: text left over from a dropped one must not join the next connection's first event.
    const parser = createSseParser(onMessage)
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return
      rearm()
      parser.push(decoder.decode(value, { stream: true }))
    }
  }

  async function loop(): Promise<void> {
    let delay = minDelayMs
    let dropped = false
    while (!closed) {
      const ctrl = new AbortController()
      current = ctrl
      let idle: ReturnType<typeof setTimeout> | undefined
      const rearm = (): void => {
        clearTimeout(idle)
        idle = setTimeout(() => ctrl.abort(), idleMs)
      }
      rearm() // Starts with the request, so a server that accepts the connection and never answers is dropped too.
      try {
        const res = await http.open('/events', ctrl.signal)
        if (!res.body) throw new Error('No stream')
        delay = minDelayMs
        if (dropped) for (const r of [...reconnects]) r()
        dropped = false
        await read(res.body.getReader(), rearm)
      } catch {
        // Fall through to the wait.
      } finally {
        clearTimeout(idle)
      }
      if (closed) return
      dropped = true
      await new Promise<void>((resolve) => {
        const t = setTimeout(resolve, delay)
        wake = () => {
          clearTimeout(t)
          resolve()
        }
      })
      wake = null
      delay = Math.min(delay * 2, maxDelayMs)
    }
  }
  void loop()

  return {
    subscribe(listener) {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },
    onReconnect(callback) {
      reconnects.add(callback)
      return () => void reconnects.delete(callback)
    },
    emit: dispatch,
    close() {
      closed = true
      current?.abort()
      wake?.()
      listeners.clear()
      reconnects.clear()
    }
  }
}
