# Tala post-MVP designs: Atlassian connector (exported images)

**Post-MVP: don't build before Phase 6 is done.**

Exported from `design-system/design-system.pen`, section `Later: Atlassian connector` (separate from `Screens · Light mode` and `Screens · Dark mode`), on 2026-12-01 by ui-designer. **These images are for reference; the `.pen` file is the source of truth.**

User decisions behind them (2026-12-01, see `.claude/CLAUDE.md` "After the MVP"):

- Tala sends Atlassian only the meeting title and the ticket keys heard in the transcript (like FIN-214), as search terms. No transcript text.
- The user connects once in Settings. Then, per meeting, a checkbox above Generate summary ("Look up Jira and Confluence") is off by default.

All frames are 1280 × 800. The same file name exists in `light/` and `dark/`.

| Flow | Screen | File |
|---|---|---|
| Settings · Connections | Settings · Connections (not connected) | `settings-connections-not-connected.png` |
| Settings · Connections | Settings · Connections (connected) | `settings-connections-connected.png` |
| Settings · Connections | Settings · Connections (connection failed) | `settings-connections-failed.png` |
| Meeting | Meeting · Transcript ready (lookup off) | `meeting-transcript-ready-lookup-off.png` |
| Meeting | Meeting · Transcript ready (lookup on) | `meeting-transcript-ready-lookup-on.png` |
| Meeting | Meeting · Transcript ready (lookup on, no keys) | `meeting-transcript-ready-lookup-on-no-keys.png` |
| Meeting | Meeting · Transcript ready (not connected) | `meeting-transcript-ready-not-connected.png` |
| Meeting | Processing · Writing summary (looking up) | `processing-writing-summary-looking-up.png` |
| Meeting | Meeting · Summary (related in Jira and Confluence) | `meeting-summary-related.png` |
| Meeting | Meeting · Summary (lookup failed) | `meeting-summary-lookup-failed.png` |

Notes:

- The Settings frames and the "related" Summary frame are drawn scrolled to the bottom, so the new section is in view.
- The "not connected" checkbox uses a new `disabled` state of the Checkbox component.
