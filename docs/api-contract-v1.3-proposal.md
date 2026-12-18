# Proposal: API contract v1.3 (Jira and Confluence connector)

> **Status:** PROPOSED (2026-12-18, revised the same day for reviewed keywords and free tools). Not live: build against `docs/api-contract.md` v1.2 until the user approves this and `architect` merges it.
> **Owner:** `architect`. Plan and reasons: `docs/plans/post-mvp-atlassian-connector.md`.
> **Breaking?** No. Every change adds something:
> - new optional request fields;
> - new response fields;
> - new routes;
> - a new job stage;
> - new codes and one event.
>
> Nothing is removed or renamed. `/health` `api_version` becomes `"1.3"`.

Each section names the v1.2 section it changes.

---

## §1 Basics: changes

### Authentication: one more route without the session token

Add rule 7: `GET /connections/atlassian/callback` is the browser's OAuth redirect target, so it can't carry the session token.
- It works only for a pending Connect whose `state` matches. Each `state` works once and expires after 10 min.
- Any other call gets the same static "This sign-in link has expired" page and changes nothing.
- The page sends `Content-Security-Policy: default-src 'none'` and has no script.
- Its query string is never logged (rule 6).

### Privacy rules: additions and one replacement

- **The Atlassian token never appears in a response, event, log or file.** The one exception is `%LOCALAPPDATA%\Tala\atlassian.dat`, which is encrypted with Windows DPAPI for the current user.
- **The backend talks to Atlassian only at its sign-in endpoints** (discovery, client registration, token, refresh, revoke). It never calls Jira, Confluence or the MCP server.
- **Keywords and the search queries built from them are never logged**, the same as transcript text.
- **Replace** "Only transcript text goes to Claude… No other route calls Claude" with:
  > Transcript text goes to Claude in two cases. First, in the summary call, with the meeting's title, date, attendees and notes, only after Generate summary or Regenerate summary (`POST /meetings/{id}/summary`). Second, in the keyword call (`POST /meetings/{id}/keywords`, Claude Haiku 5.5, no tools), only after the user ticks "Look up Jira and Confluence".
  >
  > When `POST /meetings/{id}/summary` has a `lookup`, the job first makes one **lookup** call with Atlassian's MCP server attached. That call gets **only the ticket keys and keywords in the request**, which are the ones the user approved. It never gets the transcript, the title, the notes or the attendees.
  >
  > The summary call never has Atlassian access. `POST /connections/atlassian/connect` makes one **connection check** call with no meeting data. No other route calls Claude.

---

## §2 Errors: additions

### Request errors

| Code | HTTP | When |
|---|---|---|
| `ATLASSIAN_NOT_CONNECTED` | 409 | `POST /meetings/{id}/keywords`, or `POST /meetings/{id}/summary` with `lookup`, while Atlassian isn't connected. Nothing is sent. |

- `VALIDATION_ERROR` (422) covers bad terms. `details.fields` uses the keys `lookup.keywords` and `lookup.ticket_keys`, for example "Add at least one keyword, or untick Look up Jira and Confluence."
- `API_KEY_MISSING` (409) also applies to `POST /connections/atlassian/connect` and `POST /meetings/{id}/keywords`.
- On `POST /meetings/{id}/keywords` **only**, four Claude errors are returned as **request** errors, not job errors, with the same codes and messages as §2's job table:

  | Code | HTTP |
  |---|---|
  | `NO_INTERNET` | 503 |
  | `API_KEY_INVALID` | 502 |
  | `CLAUDE_TIMEOUT` | 504 (`details.timeout_s: 60`) |
  | `CLAUDE_API_ERROR` | 502 |

**Summary check order** (v1.2 §4 "Summary") becomes:
1. `NOT_FOUND`
2. `VALIDATION_ERROR`
3. `MEETING_BUSY`
4. `INVALID_STATE`
5. `API_KEY_MISSING`
6. `ATLASSIAN_NOT_CONNECTED`

### Connection errors (in `AtlassianConnection.error`)

| Code | When |
|---|---|
| `ATLASSIAN_SIGN_IN_FAILED` | Any of these: the user cancelled; Atlassian refused the redirect (often an admin setting); the state didn't match; the token exchange failed; 10 min passed. |
| `ATLASSIAN_CHECK_FAILED` | Sign-in worked, but Claude couldn't reach Atlassian with the token. Causes: the connector is off for the Claude organization, an IP allowlist, or an MCP block by the admin. |
| `ATLASSIAN_SIGN_IN_EXPIRED` | The refresh token stopped working (revoked, or 90 days unused). The connection drops to `not_connected`. |

### Lookup errors (in `Meeting.atlassian_context.error`; the summary is still written)

| Code | When |
|---|---|
| `ATLASSIAN_SIGN_IN_EXPIRED` | As above, found during the lookup |
| `ATLASSIAN_UNAVAILABLE` | Atlassian refused or failed every call, or the lookup took over 90 s |
| `LOOKUP_BLOCKED` | The Claude organization has turned off the MCP connector |
| `LOOKUP_FAILED` | Claude's reply failed Tala's checks: a tool or input outside Tala's plan, no tool calls, or bad JSON |

These are not job errors: the meeting still ends `done`. `API_KEY_INVALID` and `NO_INTERNET` during the lookup fail the job as in v1.2.

---

## §3 Shared objects: additions

### Search-term rules (used everywhere below)

- **Ticket key:** matches `^[A-Z][A-Z0-9_]{1,9}-[1-9][0-9]{0,5}$`.
- **Keyword:** after trimming and collapsing spaces, it is 1–40 characters and at most 4 words. Allowed characters are letters and digits in any script, plus space, `-`, `.`, `_` and `'`. Nothing else is allowed.
- **Lists:** at most 10 ticket keys and 10 keywords. Duplicates are removed case-insensitively, keeping the order.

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
- `site_url` and `account_email`: set only when `connected`. They come from the connection check. `account_email` may be `null`.
- `error`: `null` or `{ "code", "message" }`. "Connection failed" is `not_connected` with `error` set. A new Connect clears it.

### `Meeting`: new fields

```json
{
  "ticket_keys": ["PROD-412", "PROD-398"],
  "keyword_suggestions": {
    "keywords": ["offline recording", "consent wording", "release 2.4", "export", "import bug"],
    "suggested_at": "2026-11-24T10:43:00Z"
  },
  "atlassian_context": {
    "state": "found",
    "search_terms": {
      "ticket_keys": ["PROD-412", "PROD-398"],
      "keywords": ["offline recording", "release 2.4"]
    },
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

- `ticket_keys`: the keys detected in the transcript. They are found on this PC and nothing is sent. At most 10, in the order first heard. `[]` when there are none, `null` before the transcript exists.
- `keyword_suggestions`: `null` until `POST /meetings/{id}/keywords` has run. After that, Claude's cleaned suggestions, from 0 to 10. They are only **suggestions**: the user's edits live in the frontend until Generate, and the approved list is whatever `POST /summary` sends.
- `atlassian_context`: `null` when the current summary was written without a lookup, or there is no summary. Otherwise:
  - `state`: `"found"`, `"none_found"` or `"failed"`;
  - `search_terms`: **exactly** the approved keys and keywords that were sent;
  - `items`: at most 10. Each `url` is `https://` on the connected site's host and was checked against Atlassian's reply. `status_category` is `"to_do"`, `"in_progress"`, `"done"` or `null`;
  - `error`: `null` or `{ "code", "message" }`;
  - `looked_up_at`: when the lookup ran.
- A failed summary keeps the previous `atlassian_context` byte for byte. `MeetingListItem` doesn't change.

### `Job`: summary stage

- `stage` for `summary` jobs: `"looking_up"` (only with `lookup`), then `"writing_summary"`. `percent` stays `null`.

---

## §4 Endpoints: changes

### Health and status

- `GET /health`: `api_version: "1.3"`.
- `GET /status` adds `"atlassian_connected": false`.

### Connections (new)

| Method | Path | Auth | Body | Response |
|---|---|---|---|---|
| GET | `/connections/atlassian` | yes | none | `200 AtlassianConnection` |
| POST | `/connections/atlassian/connect` | yes | none | `202 { "authorize_url": "https://auth.atlassian.com/authorize?…", "expires_at": "…" }`. Refused with `409 API_KEY_MISSING`. It replaces any pending attempt. While connected, the old token is kept until the new sign-in succeeds. |
| GET | `/connections/atlassian/callback` | **none** | `?code=&state=` or `?error=` | `200 text/html`, a static "You can close this tab" or failure page. The result arrives through `connection.updated`. |
| DELETE | `/connections/atlassian` | yes | none | `204`. Cancels a pending Connect, revokes the refresh token (best effort; a failure is logged, not returned) and deletes the stored token. Safe when not connected. Meetings keep their `atlassian_context`. |

- Electron main calls `POST /connect` and opens `authorize_url` only if it starts with `https://auth.atlassian.com/`. The connection isn't part of `Settings`.

### Meetings: keywords (new)

| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/meetings/{id}/keywords` | `{}` | `200 { "keywords": ["offline recording", "release 2.4"], "suggested_at": "…" }` |

- This is a synchronous Claude call: `claude-haiku-5-5`, with the transcript text only, no tools and no MCP server. The timeout is 60 s.
- It saves the result as `Meeting.keyword_suggestions`, replacing any earlier suggestions, and sends `meeting.updated`.
- `keywords` may be `[]` ("No keywords found. Add your own.").
- **Check order:**
  1. `NOT_FOUND`
  2. `MEETING_BUSY` (also when a keyword call for this meeting is already running)
  3. `INVALID_STATE` (no transcript; allowed in `transcript_ready`, `summary_failed` and `done`)
  4. `API_KEY_MISSING`
  5. `ATLASSIAN_NOT_CONNECTED`

  Claude failures come back as the request errors in §2.
- The frontend calls it the first time the checkbox is ticked and `keyword_suggestions` is `null`. Otherwise it reuses the stored suggestions, so coming back costs no call.

### Meetings: summary

| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/meetings/{id}/summary` | `{ "lookup"?: { "ticket_keys": ["PROD-412"], "keywords": ["offline recording"] } }` | `202 { "job_id": "..." }` (unchanged) |

- **No `lookup` field, or `"lookup": null`:** exactly v1.2. One Claude call, no Atlassian.
- **With `lookup`:** these are the **approved** terms: what the user sees in the review panel after editing.
  - Both lists follow the §3 search-term rules. At least one term is needed in total.
  - The keys and keywords don't have to come from `ticket_keys` or `keyword_suggestions`, because the user may add their own.
  - The job runs `looking_up`, then `writing_summary`. **Only these terms** are given to the lookup call.
- Replace "Each request makes exactly one Claude call…" with "Each request makes one Claude call, or two with `lookup` (the lookup, then the summary). The summary call never has Atlassian access."
- **Regenerate:** the frontend fills the review panel from `atlassian_context.search_terms`. If `atlassian_context` is `null`, it starts unticked. **Try again** after a failed lookup sends the same `search_terms`.

### Meetings: export and delete

- `md`, `docx`, `txt` and `summary.md`: when `atlassian_context.items` isn't empty, a Tala-written appendix `## Related in Jira and Confluence` follows the body. It has one line per item: key or "Confluence", title, status or space, and URL. The disclaimer adds "Jira and Confluence items come from Atlassian."
- `DELETE /meetings/{id}` also removes `keyword_suggestions` and `atlassian_context`.

---

## §5 Live events: addition

| Event | When | `data` |
|---|---|---|
| `connection.updated` | The Atlassian connection changes state, or gets or clears an error | `{ "provider": "atlassian", "state": "connected" }`. Refetch `GET /connections/atlassian`. |

`job.progress` also fires at the `looking_up` → `writing_summary` stage change.

---

## §6 Screen states: additions

| Screen | Driven by |
|---|---|
| Settings · Connections (not connected, connecting, connected, failed) | `GET /connections/atlassian` `state` and `error`. Connect = IPC `tala:atlassian-connect` (disabled when `api_key_set: false`). Disconnect = `DELETE`. Try again = Connect. Live updates through `connection.updated`. |
| Transcript ready · lookup off | `atlassian_connected: true`. The checkbox is frontend state, off by default. |
| Transcript ready · not connected | `atlassian_connected: false`. The checkbox is disabled, with a "Connect in Settings" link. |
| Transcript ready · suggesting keywords | `POST /meetings/{id}/keywords` in flight |
| Transcript ready · lookup on (review) | Chips from `ticket_keys` and `keyword_suggestions.keywords`. The user's edits are checked locally against the §3 rules. Generate = `POST /summary { lookup: <chips on screen> }`. |
| Transcript ready · editing / empty | Local state. Empty (no terms): Generate is disabled, matching the 422 rule. |
| Transcript ready · no keywords found | `keyword_suggestions.keywords: []` and `ticket_keys: []` |
| Transcript ready · keyword suggestion failed | `POST /keywords` returned an error. Show `message` and Try again. Adding keywords by hand still works. |
| Processing · Writing summary (looking up) | `status: "writing_summary"`, `job.progress` `stage: "looking_up"` |
| Summary · related | `atlassian_context.state: "found"`, `items`, `search_terms`. Links open through IPC `tala:open-atlassian-link {meetingId, index}`, and only for `https://` on the connected host. |
| Summary · nothing related | `atlassian_context.state: "none_found"` |
| Summary · lookup failed | `atlassian_context.state: "failed"`, `error.message`. Try again = `POST /summary { lookup: search_terms }`. |

---

## Change log line (to add on merge)

| Version | Date | Change |
|---|---|---|
| 1.3 | (on approval) | Jira and Confluence connector. Nothing removed or renamed. Adds: `/connections/atlassian` (GET, connect, unauthenticated callback, DELETE); `AtlassianConnection`; `POST /meetings/{id}/keywords` (Haiku keyword suggestions); `Meeting.ticket_keys`, `keyword_suggestions` and `atlassian_context`; `POST /meetings/{id}/summary` `lookup` with the approved `ticket_keys` and `keywords`; search-term rules; summary stage `looking_up`; `ATLASSIAN_NOT_CONNECTED`; connection and lookup codes; Claude errors as request errors on `/keywords`; `GET /status` `atlassian_connected`; `connection.updated`; export appendix; privacy rules for the keyword, lookup and connection-check calls. |
