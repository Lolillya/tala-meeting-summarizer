# Tala frontend

Electron + React + Tailwind v4. Run `npm run dev`. Checks: `npm run lint`, `npm run typecheck`, `npm test`.

## Placeholder API (Phase 4)

No backend calls yet. `src/api/` has the types and the `TalaApi` interface from `docs/api-contract.md` v1.0, and an in-memory fake. Phase 5 swaps in an HTTP client behind the same interface.

## Record screen states

Pick a scenario with the dev panel (bottom right, dev only) or the URL: `?scenario=<name>&theme=light|dark|system`.

| Scenario | Shows | Notes |
|---|---|---|
| `ready` | Record · Ready | |
| `recording` | Record · Recording | starts at 00:14:32 |
| `stopping` | Record · Stopping | stays on this step |
| `mic-silent` | Record · Mic silent | |
| `no-computer-audio` | No computer audio | tick consent to match the design |
| `no-microphone` | No microphone | tick consent |
| `disk-full` | Disk full | tick consent, press Start recording |
| `mic-blocked` | Microphone blocked | tick consent |
| `recording-960x600` | Recording at the minimum size | Electron resizes the window to 960 x 600 |
| `offline` | Backend not answering | not designed yet |

Changing the scenario starts a new fake API, so state resets.
