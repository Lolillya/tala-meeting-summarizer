import type { Apis } from '../apis'
import { createHttp, type Connection, type FetchFn } from './client'
import { createEventStream } from './events'
import { createMeetingApi } from './meeting'
import { createMeetingsApi } from './meetings'
import { createProcessingApi } from './processing'
import { createRecordApi } from './record'
import { watchForResync } from './resync'
import { createSettingsApi } from './settings'

export type { Connection } from './client'

/** The real clients for one backend (base URL and token), all on ONE shared event stream. `dispose` closes it. */
export function createHttpApis(conn: Connection, fetchFn?: FetchFn): Apis & { dispose: () => void } {
  const http = createHttp(conn, fetchFn)
  const stream = createEventStream(http)
  let shown: string | null = null
  const stopResync = watchForResync(http, stream, () => shown)
  return {
    record: createRecordApi(http, stream),
    meetings: createMeetingsApi(http, stream),
    processing: createProcessingApi(http, stream),
    meeting: createMeetingApi(http, stream, (id) => (shown = id)),
    settings: createSettingsApi(http, stream),
    dispose() {
      stopResync()
      stream.close()
    }
  }
}
