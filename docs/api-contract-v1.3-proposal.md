# Proposal: API contract v1.3 (Jira and Confluence connector)

> **Status:** PROPOSED (2026-12-18). Not live: build against `docs/api-contract.md` v1.2 until the user approves this proposal and `architect` merges it.
> **Owner:** `architect`. Plan and reasons: `docs/plans/post-mvp-atlassian-connector.md`.
> **Breaking?** No. Every change adds something: new optional request fields, new response fields, a new route group, a new job stage, new codes and one new event. No field or route is removed or renamed. `/api/v1` stays, and `/health` `api_version` becomes `"1.3"`.

Each section names the v1.2 section it changes.

---

## §1 Basics: changes

### Authentication: one more route without the session token

Add rule 7 under "Authentication":

7. `GET /connections/atlassian/callback` is the browser's OAuth redirect target, so it can't carry the token. It works only for a pending Connect whose `state` matches. Each `state` works once and expires after 10 min. Any other call gets the same static "This sign-in link has expired" page and changes nothing. The page has `Content-Security-Policy: default-src 'none'` and no script. Tala's request log never records its query string (rule 6 already covers this).

### Privacy rules: additions

- **The Atlassian token never appears in a response, event, log or file**, except `%LOCALAPPDATA%\Tala\atlassian.dat`, which is encrypted with Windows DPAPI for the current user.
- **The backend talks to Atlassian only at its sign-in endpoints** (discovery, client registration, token, refresh, revoke). It never calls Jira, Confluence or the MCP server itself.
- **Change the existing rule** "Only transcript text goes to Claude… No other route calls Claude" to:
  > Only transcript text goes to Claude, with the meeting's title, date, attendees and notes, and only after the user presses Generate summary or Regenerate summary (`POST /meetings/{id}/summary`). With `lookup_atlassian: true`, that job first makes one **lookup** call with **only the meeting title and ticket keys**, with Atlassian's MCP server attached. The summary call that follows never has Atlassian access. `POST /connections/atlassian/connect` makes one **connection check** call with no meeting data. No other route calls Claude.

---

## §2 Errors: additions

### Request errors

| Code | HTTP | When |
|---|---|---|
| `ATLASSIAN_NOT_CONNECTED` | 409 | `POST /meetings/{id}/summary` was sent with `lookup_atlassian: true`, but Atlassian isn't connected. No job is created. |

`API_KEY_MISSING` (409) also applies to `POST /connections/atlassian/connect`, because the connection check needs Claude.

**Summary check order** (v1.2 §4 "Summary") becomes: `NOT_FOUND`, `MEETING_BUSY`, `INVALID_STATE`, `API_KEY_MISSING`, `ATLASSIAN_NOT_CONNECTED`.

### Connection errors (in `AtlassianConnection.error`, never an HTTP status)

| Code | When |
|---|---|
| `ATLASSIAN_SIGN_IN_FAILED` | The user cancelled, Atlassian refused the redirect (often an admin setting), the state didn't match, the token exchange failed, or 10 min passed |
| `ATLASSIAN_CHECK_FAILED` | Sign-in worked, but Claude couldn't reach Atlassian with the token (MCP connector turned off for the Claude organization, Atlassian IP allowlist, MCP blocked by the admin) |
| `ATLASSIAN_SIGN_IN_EXPIRED` | The refresh token stopped working (`invalid_grant`, 90 days unused, or revoked). The connection drops to `not_connected`. |

### Lookup errors (in `Meeting.atlassian_context.error`; the summary is still written)

| Code | When |
|---|---|
| `ATLASSIAN_SIGN_IN_EXPIRED` | As above, found during the lookup |
| `ATLASSIAN_UNAVAILABLE` | Atlassian refused or failed every search, or the lookup took over 90 s |
| `LOOKUP_BLOCKED` | The Claude organization has turned off the MCP connector |
| `LOOKUP_FAILED` | Anything else (Claude's reply couldn't be checked) |

These are **not** job errors. The meeting still ends `done`. Anthropic-side failures in the lookup (`API_KEY_INVALID`, `NO_INTERNET`) fail the job as in v1.2, because the summary call would fail the same way.

---

## §3 Shared objects: additions

### `AtlassianConnection` (new)

```json
{
  "state": "connected",
  "site_url": "https://brightline.atlassian.net",
  "account_email": "maria.santos@brightline.io",
  "connected_at": "2026-12-20T09:12:00Z",
  "error": null
}
```

- `state`: `"not_connected"`, `"connecting"` (the browser sign-in is open, up to 10 min) or `"connected"`.
- `site_url` and `account_email`: set only when `connected`. They come from the connection check. `account_email` may be `null` if Atlassian doesn't share it.
- `error`: `null`, or `{ "code", "message" }` with a connection error code. It is set with `not_connected` after a failed Connect, or after the sign-in expired. A new Connect clears it.
- "Connection failed" in the design is `state: "not_connected"` with `error` set.

### `Meeting`: new fields

```json
{
  "ticket_keys": ["PROD-412", "PROD-398"],
  "atlassian_context": {
    "state": "found",
    "search_terms": { "title": "Weekly product sync", "ticket_keys": ["PROD-412", "PROD-398"] },
    "items": [
      {
        "source": "jira",
        "key": "PROD-412",
        "title": "Offline recording for release 2.4",
        "status": "In progress",
        "status_category": "in_progress",
        "url": "https://brightline.atlassian.net/browse/PROD-412",
        "space": null
      },
      {
        "source": "confluence",
        "key": null,
        "title": "Release 2.4 plan",
        "status": null,
        "status_category": null,
        "url": "https://brightline.atlassian.net/wiki/spaces/PROD/pages/123456",
        "space": "Product space"
      }
    ],
    "error": null,
    "looked_up_at": "2026-11-24T10:43:20Z"
  }
}
```

- `ticket_keys`: the keys found in the transcript (rule in the plan, §5): at most 10, normalized `KEY-123`, in the order first heard. `[]` when there are none, and `null` before the transcript exists. The Transcript ready panel shows these together with `title` as "the search terms".
- `atlassian_context`: `null` when the current summary was written without a lookup, or there is no summary. Otherwise:
  - `state`: `"found"`, `"none_found"` or `"failed"`;
  - `search_terms`: exactly what was sent;
  - `items`: at most 10. Every `url` is `https://` on the connected site's host, and each was checked against Atlassian's reply. `source` is `"jira"` or `"confluence"`. `key` is set for Jira. `status_category` is `"to_do"`, `"in_progress"`, `"done"` or `null`, and drives the status pill;
  - `error`: `null` or `{ "code", "message" }` with a lookup error code;
  - `looked_up_at`: when the lookup ran.
- **A failed summary keeps the previous `atlassian_context`** together with the previous summary, byte for byte.
- `MeetingListItem` doesn't change.

### `Job`: summary stage

- `stage` for `summary` jobs: `"looking_up"` (only with `lookup_atlassian: true`), then `"writing_summary"`. `percent` stays `null` in both.

---

## §4 Endpoints: changes

### Health and status

- `GET /health`: `api_version` is `"1.3"`.
- `GET /status` adds `"atlassian_connected": false`.

### Connections (new)

| Method | Path | Auth | Body | Response |
|---|---|---|---|---|
| GET | `/connections/atlassian` | yes | none | `200 AtlassianConnection` |
| POST | `/connections/atlassian/connect` | yes | none | `202 { "authorize_url": "https://auth.atlassian.com/authorize?…", "expires_at": "…" }`. Refused with `409 API_KEY_MISSING`. A Connect while connected or connecting starts over and replaces the pending attempt. A Connect while connected keeps the old token until the new sign-in succeeds. |
| GET | `/connections/atlassian/callback` | **none** | `?code=&state=` (or `?error=`) | `200 text/html`: a static page ("Tala is connected. You can close this tab and go back to Tala." or the failure line). The result arrives by `connection.updated`. |
| DELETE | `/connections/atlassian` | yes | none | `204`. Cancels a pending Connect, revokes the refresh token at Atlassian (best effort; a failure is logged, not returned) and deletes the stored token. Safe when not connected. Meetings keep their `atlassian_context`. |

- Electron main, not the renderer, calls `POST /connect` and opens `authorize_url` in the default browser, and only if it starts with `https://auth.atlassian.com/`.
- The connection isn't part of `Settings`. `PATCH /settings` doesn't accept it.

### Meetings: summary

| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/meetings/{id}/summary` | `{ "lookup_atlassian"?: false }` | `202 { "job_id": "..." }` (unchanged) |

- `lookup_atlassian` defaults to `false`, so `{}` behaves exactly as in v1.2. With `true`, the job runs stage `looking_up`, then `writing_summary`.
- Replace the v1.2 sentence "Each request makes exactly one Claude call…" with "Each request makes one Claude call, or two when `lookup_atlassian` is `true` (the lookup, then the summary). The summary call never has Atlassian access."
- **Regenerate:** the frontend sends `lookup_atlassian: true` if the meeting's `atlassian_context` is not `null`, and `false` otherwise. Try again after a lookup failure sends `true`.

### Meetings: export and delete

- `md`, `docx`, `txt` and `summary.md` on disk: when `atlassian_context.items` isn't empty, a Tala-written appendix `## Related in Jira and Confluence` follows the summary body. It has one line per item: key or "Confluence", title, status or space, and URL. The header disclaimer adds "Jira and Confluence items come from Atlassian."
- `DELETE /meetings/{id}` also removes the meeting's `atlassian_context`.

---

## §5 Live events: addition

| Event | When | `data` |
|---|---|---|
| `connection.updated` | The Atlassian connection changes state, or gets or clears an error | `{ "provider": "atlassian", "state": "connected" }`. Refetch `GET /connections/atlassian`. |

`job.progress` for summary jobs now also arrives at the `looking_up` → `writing_summary` stage change (the existing rule "at each stage change").

---

## §6 Screen states: additions

| Screen | Driven by |
|---|---|
| Settings · Connections (not connected) | `GET /connections/atlassian` `state: "not_connected"`, `error: null`. Connect = Electron IPC `tala:atlassian-connect`. The button is disabled when `api_key_set: false`. |
| Settings · Connections (connecting) | `state: "connecting"` (button busy until `connection.updated`) |
| Settings · Connections (connected) | `state: "connected"`, `site_url`, `account_email`. Disconnect = `DELETE /connections/atlassian`. |
| Settings · Connections (connection failed) | `state: "not_connected"` with `error` (`ATLASSIAN_SIGN_IN_FAILED`, `ATLASSIAN_CHECK_FAILED`, `ATLASSIAN_SIGN_IN_EXPIRED`). Try again = Connect. |
| Meeting · Transcript ready (lookup off / on) | `status: "transcript_ready"`, `GET /status` `atlassian_connected: true`. The checkbox state is frontend-only, off by default. The panel shows `title` and `ticket_keys`. Generate = `POST /summary { lookup_atlassian }`. |
| Meeting · Transcript ready (lookup on, no keys) | as above with `ticket_keys: []` ("No ticket keys found. Tala will search by title only.") |
| Meeting · Transcript ready (not connected) | `atlassian_connected: false`. The checkbox is disabled, with a "Connect in Settings" link. |
| Processing · Writing summary (looking up) | `status: "writing_summary"`, `job.progress` `stage: "looking_up"`, then `"writing_summary"` |
| Meeting · Summary (related) | `status: "done"`, `atlassian_context.state: "found"`, `items`. Links open through IPC `tala:open-atlassian-link {meetingId, index}`: main opens only `https://` on the connected site's host. |
| Meeting · Summary (lookup failed) | `atlassian_context.state: "failed"`, `error.message`. Try again = `POST /summary { "lookup_atlassian": true }`. |
| Meeting · Summary (nothing related) | `atlassian_context.state: "none_found"`. A quiet note under the summary. There is no frame yet: frontend-dev uses the "lookup failed" layout in neutral style, and ui-designer confirms it in U1. |

---

## Change log line (to add on merge)

| Version | Date | Change |
|---|---|---|
| 1.3 | (on approval) | Jira and Confluence connector, nothing removed or renamed: `/connections/atlassian` (GET, connect, unauthenticated callback, DELETE), `AtlassianConnection`, `Meeting.ticket_keys` and `Meeting.atlassian_context`, `POST /meetings/{id}/summary` `lookup_atlassian`, summary stage `looking_up`, `ATLASSIAN_NOT_CONNECTED`, connection and lookup codes, `GET /status` `atlassian_connected`, `connection.updated` event, export appendix, privacy rules for the lookup and connection-check calls |
