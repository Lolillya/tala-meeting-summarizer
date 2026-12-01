/** What the main process tells the app page about Tala's local backend. `off` is a dev/test switch (TALA_NO_BACKEND). */
export type BackendState =
  | { state: 'starting' }
  | { state: 'ready'; baseUrl: string; token: string }
  | { state: 'failed'; message: string }
  | { state: 'off' }
