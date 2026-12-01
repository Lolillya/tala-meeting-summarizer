import { ApiError } from '../types'

/** Where the local backend is and the session token it expects (from `window.tala.backend()`). */
export interface Connection {
  baseUrl: string
  token: string
}

export type FetchFn = typeof fetch

export interface Http {
  /** One JSON call. `204` resolves to `undefined`. */
  json<T>(method: string, path: string, body?: object): Promise<T>
  /** `GET /events` with the Bearer header. The caller reads the body. */
  open(path: string, signal: AbortSignal): Promise<Response>
  /** The audio URL. The one place `?token=` is used (contract §1, rule 3). */
  audioUrl(meetingId: string, track: 'me' | 'others'): string
}

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)

/** Contract §2: `{ "error": { code, message, details } }`. Anything else (plain-text refusals from the server layer) gets a generic error. */
export async function toApiError(res: Response): Promise<ApiError> {
  try {
    const body: unknown = await res.json()
    const error = isRecord(body) ? body['error'] : undefined
    if (isRecord(error) && typeof error['code'] === 'string' && typeof error['message'] === 'string') {
      return new ApiError(res.status, { code: error['code'], message: error['message'], details: isRecord(error['details']) ? error['details'] : {} })
    }
  } catch {
    // Not JSON: fall through.
  }
  const server = res.status >= 500
  return new ApiError(res.status, {
    code: server ? 'INTERNAL_ERROR' : 'BAD_REQUEST',
    message: server ? 'Something went wrong inside Tala. Try again.' : "Tala couldn't complete that request.",
    details: {}
  })
}

/** An id as one safe path segment. */
export const seg = (id: string): string => encodeURIComponent(id)

export function createHttp(conn: Connection, fetchFn: FetchFn = (input, init) => fetch(input, init)): Http {
  const api = `${conn.baseUrl}/api/v1`
  const headers = (extra?: Record<string, string>): Record<string, string> => ({ Authorization: `Bearer ${conn.token}`, ...extra })

  async function send(url: string, init: RequestInit): Promise<Response> {
    let res: Response
    try {
      res = await fetchFn(url, init)
    } catch (cause) {
      // The backend can't be reached. The screens show their own "Tala isn't responding" state.
      throw new Error("Tala isn't responding", { cause })
    }
    if (!res.ok) throw await toApiError(res)
    return res
  }

  return {
    async json<T>(method: string, path: string, body?: object): Promise<T> {
      const res = await send(`${api}${path}`, {
        method,
        headers: headers(body === undefined ? undefined : { 'Content-Type': 'application/json' }),
        body: body === undefined ? undefined : JSON.stringify(body)
      })
      return (res.status === 204 ? undefined : await res.json()) as T
    },
    open: (path, signal) => send(`${api}${path}`, { headers: headers({ Accept: 'text/event-stream' }), signal }),
    audioUrl: (meetingId, track) => `${api}/meetings/${seg(meetingId)}/audio/${track}?token=${encodeURIComponent(conn.token)}`
  }
}
