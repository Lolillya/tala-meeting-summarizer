import { ApiError } from '../types'
import type { Http } from './client'
import type { EventStream, StreamEvent } from './events'
import { watchForResync } from './resync'

const notFound = new ApiError(404, { code: 'NOT_FOUND', message: 'No such meeting', details: {} })

function setup(answers: Record<string, unknown>, shown: string | null = null) {
  const listeners: ((e: StreamEvent) => void)[] = []
  let reconnect: () => void = () => undefined
  const emitted: StreamEvent[] = []
  const stream: EventStream = {
    subscribe: (l) => (listeners.push(l), () => undefined),
    onReconnect: (cb) => ((reconnect = cb), () => undefined),
    emit: (e) => emitted.push(e),
    close: () => undefined
  }
  const calls: string[] = []
  const http = {
    json: async (_m: string, path: string) => {
      calls.push(path)
      const answer = answers[path]
      if (answer instanceof Error) throw answer
      return answer
    }
  } as unknown as Http
  watchForResync(http, stream, () => shown)
  return { send: (e: StreamEvent) => listeners.forEach((l) => l(e)), reconnect, emitted, calls }
}

const job = { id: 'job_1', kind: 'transcribe', meeting_id: 'mtg_1', state: 'running' } as never

describe('Refetch after a reconnect', () => {
  it('reads jobs and the current recording, replays the jobs, and updates a meeting whose job is gone', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_1': { status: 'transcript_ready', duration_s: 5 } })
    t.send({ type: 'job.progress', data: job })
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(1))
    expect(t.calls).toEqual(expect.arrayContaining(['/jobs', '/recordings/current', '/meetings/mtg_1']))
    expect(t.emitted[0]).toEqual({ type: 'meeting.updated', data: { meeting_id: 'mtg_1', status: 'transcript_ready' } })
  })

  it('replays a job that is still running and leaves its meeting alone', async () => {
    const t = setup({ '/jobs': { items: [job] }, '/recordings/current': null })
    t.send({ type: 'job.progress', data: job })
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(1))
    expect(t.emitted[0]).toEqual({ type: 'job.progress', data: job })
    expect(t.calls).not.toContain('/meetings/mtg_1')
  })

  it('tells the Record screen a recording that ended while offline has stopped', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_2': { status: 'transcribing', duration_s: 90 } })
    t.send({ type: 'recording.started', data: { meeting_id: 'mtg_2', started_at: '', tracks: ['me'], warnings: [] } })
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(2))
    expect(t.emitted.map((e) => e.type)).toEqual(['recording.stopped', 'meeting.updated'])
    expect(t.emitted[0]).toMatchObject({ data: { reason: 'user', duration_s: 90 } })
  })

  it('one meeting deleted during the gap does not stop the others, and is not busy afterwards', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_1': notFound, '/meetings/mtg_3': { status: 'transcript_ready', duration_s: 5 } })
    t.send({ type: 'job.progress', data: job })
    t.send({ type: 'job.progress', data: { id: 'job_3', kind: 'transcribe', meeting_id: 'mtg_3', state: 'running' } as never })
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(2))
    expect(t.emitted).toEqual([
      { type: 'meeting.deleted', data: { meeting_id: 'mtg_1' } },
      { type: 'meeting.updated', data: { meeting_id: 'mtg_3', status: 'transcript_ready' } }
    ])
    t.calls.length = 0
    t.reconnect()
    await vi.waitFor(() => expect(t.calls).toContain('/jobs'))
    await new Promise((r) => setTimeout(r, 10))
    expect(t.calls).not.toContain('/meetings/mtg_1')
  })

  it('a recording whose meeting was deleted during the gap is dropped, not reported as stopped', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_2': notFound })
    t.send({ type: 'recording.started', data: { meeting_id: 'mtg_2', started_at: '', tracks: ['me'], warnings: [] } })
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(1))
    expect(t.emitted[0]).toEqual({ type: 'meeting.deleted', data: { meeting_id: 'mtg_2' } })
  })

  it('a failed read that is not a 404 keeps the meeting busy for the next reconnect', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_1': new Error('offline') })
    t.send({ type: 'job.progress', data: job })
    t.reconnect()
    await vi.waitFor(() => expect(t.calls).toContain('/meetings/mtg_1'))
    t.calls.length = 0
    t.reconnect()
    await vi.waitFor(() => expect(t.calls).toContain('/meetings/mtg_1'))
    expect(t.emitted).toEqual([])
  })

  it('re-reads the meeting on screen even when it was not busy (a job started and finished during the gap)', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_9': { status: 'done', duration_s: 5 } }, 'mtg_9')
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(1))
    expect(t.emitted[0]).toEqual({ type: 'meeting.updated', data: { meeting_id: 'mtg_9', status: 'done' } })
  })

  it('the meeting on screen that was deleted during the gap is reported as deleted', async () => {
    const t = setup({ '/jobs': { items: [] }, '/recordings/current': null, '/meetings/mtg_9': notFound }, 'mtg_9')
    t.reconnect()
    await vi.waitFor(() => expect(t.emitted).toHaveLength(1))
    expect(t.emitted[0]).toEqual({ type: 'meeting.deleted', data: { meeting_id: 'mtg_9' } })
  })
})
