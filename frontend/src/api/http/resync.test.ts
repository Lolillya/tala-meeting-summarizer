import type { Http } from './client'
import type { EventStream, StreamEvent } from './events'
import { watchForResync } from './resync'

function setup(answers: Record<string, unknown>) {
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
      return answers[path]
    }
  } as unknown as Http
  watchForResync(http, stream)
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
  })
})
