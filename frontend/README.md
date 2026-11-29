# Tala frontend

Electron + React + Tailwind v4. Run `npm run dev`. Checks: `npm run lint`, `npm run typecheck`, `npm test`.

`npm test` runs `scripts/vitest.mjs`, which switches to the real path of the current folder first. That makes it work from a shell that starts in `c:\...` as well as `C:\...`; plain `npx vitest` from `c:\...` loads React twice and fails with "Invalid hook call".

## Placeholder API (Phase 4)

No backend calls yet. `src/api/` has the types and interfaces from `docs/api-contract.md` and in-memory fakes. Phase 5 swaps in an HTTP client that implements the same interfaces.

- `TalaApi` (`tala-api.ts`, `types.ts`): the Record screen. Fake: `fake/fake-api.ts`.
- `MeetingsApi` (`meetings-api.ts`, `meetings-types.ts`): the Meetings screen. Fake: `fake/fake-meetings-api.ts`.

## Scenarios

Pick one with the dev panel (bottom right, dev only) or the URL: `?scenario=<name>&theme=light|dark|system`. Changing the scenario starts new fakes, so state resets.

### Record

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
| `recording-960x600` | Recording at the minimum size | Electron resizes the window to 960 × 600 |
| `offline` | Backend not answering | not designed yet |

### Meetings

| Scenario | Shows | Notes |
|---|---|---|
| `meetings` | Meetings · List | the 8 meetings of the design |
| `meetings-many` | A long list | 60+ rows, every status, very long titles (scroll and truncation) |
| `meetings-empty` | Meetings · Empty | |
| `meetings-search` | A search with results | the box starts with "sync" |
| `meetings-no-results` | A search with no results | the box starts with "zebra"; not designed yet |
| `meetings-960x600` | The list at the minimum size | Electron resizes the window to 960 × 600 |
| `meetings-offline` | Backend not answering | not designed yet |

The Meetings item in the sidebar (or rail) opens the list from any scenario. Write summary and Retry change a row to Writing summary, then Done after 3 seconds.
