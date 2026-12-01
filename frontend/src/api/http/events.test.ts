import { createEventStream, createSseParser, type SseMessage, type StreamEvent } from './events'
import type { Http } from './client'

function parse(chunks: string[]): SseMessage[] {
  const out: SseMessage[] = []
  const p = createSseParser((m) => out.push(m))
  for (const c of chunks) p.push(c)
  return out
}

describe('SSE parser', () => {
  it('reads an event split at any point', () => {
    const text = 'event: job.done\ndata: {"a":1}\n\n'
    for (let i = 1; i < text.length; i++) expect(parse([text.slice(0, i), text.slice(i)])).toEqual([{ event: 'job.done', data: '{"a":1}' }])
  })

  it('handles CRLF, CR and a CRLF split across chunks', () => {
    expect(parse(['event: a\r\ndata: 1\r\n\r\n'])).toEqual([{ event: 'a', data: '1' }])
    expect(parse(['event: a\r', '\ndata: 1\r', '\n\r', '\n'])).toEqual([{ event: 'a', data: '1' }])
    expect(parse(['event: a\rdata: 1\r\r', ': next\n'])).toEqual([{ event: 'a', data: '1' }])
  })

  it('joins multi-line data with a newline', () => {
    expect(parse(['event: a\ndata: one\ndata: two\n\n'])).toEqual([{ event: 'a', data: 'one\ntwo' }])
  })

  it('ignores comments, ids and messages with an empty event name', () => {
    expect(parse([': connected\n\n', ': ping\nevent: a\nid: 7\nretry: 5\ndata: x\n\n', 'data: nameless\n\n', 'event: \ndata: blank\n\n'])).toEqual([{ event: 'a', data: 'x' }])
  })

  it('keeps a value with no space after the colon', () => {
    expect(parse(['event:a\ndata:{"x":2}\n\n'])).toEqual([{ event: 'a', data: '{"x":2}' }])
  })
})

const enc = new TextEncoder()
/** A stream the test feeds by hand, and ends or breaks when it wants. */
function controlled(): { response: Response; push(text: string): void; end(): void } {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) })
  return { response: new Response(body), push: (t) => controller.enqueue(enc.encode(t)), end: () => controller.close() }
}

const tick = (): Promise<void> => new Promise((r) => setTimeout(r, 0))

describe('Event stream', () => {
  it('parses events for every subscriber on one connection and ignores ping and unknown events', async () => {
    const s = controlled()
    let opens = 0
    const http: Pick<Http, 'open'> = { open: async () => (opens++, s.response) }
    const stream = createEventStream(http)
    const a: StreamEvent[] = []
    const b: StreamEvent[] = []
    stream.subscribe((e) => a.push(e))
    stream.subscribe((e) => b.push(e))
    s.push(': connected\n\nevent: ping\ndata: {}\n\nevent: mystery\ndata: {}\n\nevent: meeting.updated\ndata: {"meeting_id":"m","status":"done"}\n\n')
    await tick()
    await tick()
    expect(opens).toBe(1)
    expect(a).toEqual([{ type: 'meeting.updated', data: { meeting_id: 'm', status: 'done' } }])
    expect(b).toEqual(a)
    stream.close()
  })

  it('reconnects with a backoff after a drop, then tells the caller to refetch', async () => {
    vi.useFakeTimers()
    try {
      const first = controlled()
      const second = controlled()
      const answers: (Response | Error)[] = [first.response, new Error('down'), second.response]
      const times: number[] = []
      const http: Pick<Http, 'open'> = {
        open: async () => {
          times.push(Date.now())
          const next = answers.shift()
          if (!next) return new Promise<Response>(() => undefined)
          if (next instanceof Error) throw next
          return next
        }
      }
      const stream = createEventStream(http, { minDelayMs: 1000, maxDelayMs: 5000 })
      const reconnected = vi.fn()
      stream.onReconnect(reconnected)
      await vi.advanceTimersByTimeAsync(0)
      expect(reconnected).not.toHaveBeenCalled()
      first.end() // the connection drops
      await vi.advanceTimersByTimeAsync(0)
      await vi.advanceTimersByTimeAsync(1000) // retry 1 fails
      await vi.advanceTimersByTimeAsync(2000) // retry 2 works
      expect(times.map((t) => t - times[0])).toEqual([0, 1000, 3000])
      expect(reconnected).toHaveBeenCalledTimes(1)
      stream.close()
    } finally {
      vi.useRealTimers()
    }
  })

  it('treats a silent connection as dead and reconnects', async () => {
    vi.useFakeTimers()
    try {
      let opens = 0
      const http: Pick<Http, 'open'> = {
        open: (_path, signal) => {
          opens++
          return Promise.resolve(new Response(new ReadableStream<Uint8Array>({ start: (c) => signal.addEventListener('abort', () => c.error(new Error('aborted'))) })))
        }
      }
      const stream = createEventStream(http, { idleMs: 45_000, minDelayMs: 1000 })
      await vi.advanceTimersByTimeAsync(45_000)
      await vi.advanceTimersByTimeAsync(1000)
      expect(opens).toBe(2)
      stream.close()
    } finally {
      vi.useRealTimers()
    }
  })

  it('drops a connection that never answers, counting from the request', async () => {
    vi.useFakeTimers()
    try {
      let opens = 0
      const http: Pick<Http, 'open'> = {
        open: (_path, signal) => {
          opens++
          return new Promise<Response>((_resolve, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))))
        }
      }
      const stream = createEventStream(http, { idleMs: 45_000, minDelayMs: 1000 })
      await vi.advanceTimersByTimeAsync(45_000)
      await vi.advanceTimersByTimeAsync(1000)
      expect(opens).toBe(2)
      stream.close()
    } finally {
      vi.useRealTimers()
    }
  })

  it('leftover text from a dropped connection does not join the next connection first event', async () => {
    vi.useFakeTimers()
    try {
      const first = controlled()
      const second = controlled()
      const answers = [first.response, second.response]
      const http: Pick<Http, 'open'> = { open: async () => answers.shift() ?? new Promise<Response>(() => undefined) }
      const stream = createEventStream(http, { minDelayMs: 1000 })
      const seen: StreamEvent[] = []
      stream.subscribe((e) => seen.push(e))
      await vi.advanceTimersByTimeAsync(0)
      first.push('event: meeting.updated\ndata: {"meeting_id":"old"') // cut off mid-event
      await vi.advanceTimersByTimeAsync(0)
      first.end()
      await vi.advanceTimersByTimeAsync(1000)
      second.push('event: meeting.updated\ndata: {"meeting_id":"m","status":"done"}\n\n')
      await vi.advanceTimersByTimeAsync(0)
      expect(seen).toEqual([{ type: 'meeting.updated', data: { meeting_id: 'm', status: 'done' } }])
      stream.close()
    } finally {
      vi.useRealTimers()
    }
  })

  it('stops for good after close', async () => {
    vi.useFakeTimers()
    try {
      let opens = 0
      const http: Pick<Http, 'open'> = { open: async () => (opens++, Promise.reject(new Error('down'))) }
      const stream = createEventStream(http)
      await vi.advanceTimersByTimeAsync(0)
      stream.close()
      await vi.advanceTimersByTimeAsync(20_000)
      expect(opens).toBe(1)
    } finally {
      vi.useRealTimers()
    }
  })
})
