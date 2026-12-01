# Tala design system

The general project guide is in `.claude/claude.md`. This file covers the design system only.

- **Source of truth:** `design-system/design-system.pen` (pen.dev). Edit it only through the pencil MCP tools.
- **Token values: `design-system/tokens.json` is the single source** (HSL, plus a "use" note for each color). Never pick colors on your own, and never edit them in the pen.dev UI.
- **Status:** Phases 1 and 2 (light mode) are **complete** as of 2026-11-28, after 5 review rounds and a final independent critique. Dark-mode screens are deferred.
- **Token workflow:**
  1. Edit `tokens.json`.
  2. Run `node design-system/scripts/build-tokens.mjs`. It writes `frontend/src/styles/tokens.css`, the generated tables in `colors.md` and `scripts/pen-variables.json`.
  3. Push `pen-variables.json` into pen.dev with `SetVariables(payload, true)` through the MCP. Diff against `GetVariables()` first; it should report 0 mismatches afterwards.

  The build fails if any of its 156 WCAG AA checks fails.
- **Folder note:** the project guide says `design/`, but the design files live in `design-system/`.

## How we design

- **Component library: shadcn/ui** (React, Tailwind v4). Model each pen.dev component on its shadcn counterpart (Button, Input, Checkbox, Switch, Select, Tabs, Dialog, Sonner toast, Badge, Progress, Card, Separator, Tooltip), using shadcn's variant names where they exist (`default`, `secondary`, `ghost`, `destructive`, `outline`).
- **Styling guidance:** the `ui-ux-pro-max` skill (`--stack shadcn`).
- **Evaluation:** the `taste-skill` app-screen rules (`references/app-screens.md`). The output must not look AI-generated.

## Variables (136)

- Theme axis `mode` = `light` | `dark`. To render a frame dark, put `theme: {mode: "dark"}` on it.
- Names export to CSS with `/` replaced by `-`: `color/bg/app` becomes `--color-bg-app`.
- **Color:** 44 variables (including `danger/hover` and `danger/pressed`) plus 3 shadow colors. `tokens.json` holds them as HSL, and pen.dev stores the hex equivalent.
- **Type:** `type/<style>/{family,size,line-height,weight,letter-spacing}` for display, h1, h2, h3, body-lg, body, body-sm, caption, label and mono.
  - `family` points to `$font/ui` (Inter) or `$font/mono` (JetBrains Mono). Only `display` and `mono` use mono.
  - For CSS: `font/ui-stack` = `Inter, "Segoe UI", system-ui, sans-serif` and `font/mono-stack` = `"JetBrains Mono", Consolas, ui-monospace, monospace`.
- **Space:** `space/0`–`space/16` on a 4 px grid. **Radius:** sm 4, md 6, lg 8, xl 12, full 9999.
- **Shadow:** `shadow/{sm,md,lg}/{y,blur,color}`.
- **Size:** `size/control-{md,lg}` (32/40). `control-sm` was removed, so 32 px is the smallest control and the minimum click target. `size/icon-{sm,md,lg}` is 16/20/24.
- **Focus:** `focus/width` 2 and `focus/offset` 2, colored `color/border/focus`.
- **Motion:**
  - `motion/duration/{fast,base,slow}` = 100/200/300 ms: hover and press / menus, tooltips and toasts / dialogs.
  - `motion/easing/{standard,enter,exit}`.
  - Exits use the faster duration.
  - With reduced motion: no movement, a short fade only, and the record pulse becomes a steady dot.
- **pen.dev quirk:** an `icon` node's `width` and `height` don't accept variables (they get stored as 0). Give icons numbers that match `size/icon-*`.

## Decisions (and why)

- **Primary button = near-black ink** (`color/primary/*`, label `text/on-primary`). It's inverted in dark mode. The user chose this, and it matches the shadcn default and the taste study. There is one per view.
- **Indigo means "Tala at work".** It's used for progress bars, live level meters, and the "Transcribing" and "Writing minutes" badges, plus focus rings and links. It never goes on controls: buttons, toggles, checkboxes and the active tab underline are ink, and selected rows and nav items use the grey `bg/pressed`. Keep it to roughly 3% of a screen. This changed in review 4, following the taste skill's "colour on data, not chrome" rule.
- **Row lines:** table and list rows use `border/subtle`. Header rules and card edges keep `border/default`.
- **For Phase 4 (from the taste inspector):**
  - Numbers in tables and anything that updates use `font-variant-numeric: tabular-nums`.
  - Status badges get `white-space: nowrap; flex: none`, so they never squeeze.
  - pen.dev's HTML export doesn't match the canvas exactly (row alignment, sidebar height), so treat the canvas as the reference.
- **Indigo was kept on purpose.** The taste skill flags indigo and violet accents as a generated-UI tell. The user kept indigo anyway. When running its inspector, pass `--allow` for the palette rule and say so in the report.
- **Record red** appears only while recording (record button, live dot, "Recording" badge). In dark mode its label is near-black (`text/on-accent`).
- **Danger is crimson rose** (hue 346), measurably apart from record red (ΔE2000 10 or more in both themes), and appears only inside confirmation dialogs.
- **Speakers have their own colors:** Me is teal and Others is berry. Neither is shared with links or status.
- **Info badge background** is deepened so it doesn't match the indigo "Transcribing" badge.
- **Borders:** `border/default` and `border/strong` are decorative. Control outlines use `border/input` (3:1). Disabled controls keep the `border/input` outline (3:1) while their label uses `text/disabled`, which is below 3:1 (WCAG exempts disabled text).
- **Surfaces are flat.** Cards get a border and no shadow. Shadows only go on things that float: `sm` for tooltips and popovers, `md` for menus and toasts, `lg` for dialogs.
- **Radius stays tight:** controls `md` (6), cards and panels `lg` (8), dialogs `xl` (12). This also fits Windows 11.
- **Type:** an app scale, not a landing page. h1 24, h2 18, h3 16, body 14, label (buttons) 14/500, reading text `body-lg` 16/1.6 at about 680 px wide. `body-sm` 13 and `caption` 12 are for metadata only. Letter spacing is 0 at 16 px and below. Mono is used only for times (the timer, `display` 40, and transcript timestamps). Sentence case only: no uppercase tracked labels or eyebrows.
- **Status** always combines color, an icon and a word. Badges use `<status>/subtle-bg` with `<status>/text`.

## shadcn mapping (for the Step 3 export)

| shadcn var | Tala token |
|---|---|
| `--background` | `color/bg/app` |
| `--foreground` | `color/text/primary` |
| `--card`, `--popover` | `color/bg/surface`, `color/bg/surface-raised` |
| `--primary` / `--primary-foreground` | `color/primary/default` / `color/text/on-primary` |
| `--secondary` | `color/bg/subtle` |
| `--muted` / `--muted-foreground` | `color/bg/subtle` / `color/text/muted` |
| `--accent` / `--accent-foreground` | `color/bg/hover` / `color/text/primary` (shadcn's "accent" means the hover surface, not the brand color) |
| `--destructive` | `color/danger/default` |
| `--border` / `--input` / `--ring` | `color/border/default` / `color/border/input` / `color/border/focus` |
| `--radius` | `radius/md` |

The dark theme uses `[data-theme="dark"]`. Tailwind v4 needs `@custom-variant dark (&:where([data-theme=dark], [data-theme=dark] *));`.

## Screens (Phase 2 draft, currently inside `design-system.pen`)

- **Where they are:** the screens currently sit in `design-system.pen`, to the right of the Tokens page. The pen.dev MCP writes only to the active file, and `screens.pen` is still empty. Moving them there needs the user to open `screens.pen` in pen.dev, and then a rebuild, because nodes can't be copied across files.
- **Canvas layout (reorganised 2026-11-28):** the document root holds only two section frames, both laid out automatically.
  - **`Design system`:** a row with `Tokens`, `Shell components`, `Component library`, `Components` and `Guidelines`.
  - **`Screens · Light mode`:** below it, one row per flow, each headed by its flow name: Record, Processing, Meeting, Meeting · menus and dialogs, Meetings, Settings, First run.
  - **Placing new work:** put new screens in their flow's `Frames` row, and new design-system pages in `Design system pages`. Never place frames at fixed coordinates in the root.
  - **`Screens · Dark mode`** (added 2026-11-28): a third section below the light one, with the same frames (36 since the contract v1.0 states) and the same names. Each screen has `theme: {mode: "dark"}`, and the Settings theme switch shows "Dark". A scan found no hard-coded colours; everything follows the tokens.
  - **Keeping the two in sync:** the dark screens are *copies*, not instances. After changing a light screen, don't hand-edit the dark one. Regenerate it:
    1. Delete the `Screens · Dark mode` section.
    2. `Copy` the `Screens · Light mode` section below it, named `Screens · Dark mode`.
    3. Set every `theme: {mode: "light"}` inside it to `dark`.
    4. Set its `Theme switch` instances to `{selected: "2"}`.
    5. Update the section title and subtitle.

    That's one `execute` call.

- **Start-up screens (2026-12-01):** a `Start-up` flow is the first row of both screen sections (38 frames per theme now).
  - **Start-up · Starting:** title bar only (no sidebar: nothing works yet), the two-lane mark at 40 px, "Tala is starting…" in `text/primary` (not indigo), "This can take up to a minute the first time.", and a 240 px indeterminate Progress bar. The bar carries the indigo "Tala at work"; the heading stays ink.
  - **Start-up · Not ready:** the same mark position, "Tala isn't ready", the reason in `body-lg`, the safe note as a `bg/subtle` note with the hard-drive icon, then Try again (primary, rotate-cw) and Quit (secondary).
  - Both stacks start at the same top offset (a 216 px spacer under the title bar), so the mark doesn't jump when Starting turns into Not ready.
- **Checkbox `disabled` state (2026-12-01):** box `bg/subtle` with the `border/input` outline (3:1), label `text/disabled`. Added for the post-MVP "Look up Jira and Confluence" checkbox; not used by MVP screens yet.
- **`Later: Atlassian connector` (2026-12-01):** a fourth root section below the dark one, with a warning badge "Post-MVP: don't build before Phase 6 is done". It holds light and dark rows (10 frames each); dark ones are copies with `theme: {mode: "dark"}`, kept by hand, not by the regenerate recipe. Exports are in `docs/designs/post-mvp/`. When regenerating the dark screens, leave this section alone, but move it down if the dark section grows.
- 17 light-mode frames at 1280×800: Record (ready, recording, no computer audio), Processing (transcribing, writing minutes), Meetings (list, empty), Meeting (transcript ready, minutes, transcript, audio, minutes failed), Settings (normal, needs API key), First run (welcome, about you, check setup).
- **Added in review 2 (column x 7280 and x 8640):**
  - Meeting screens: Export menu, More menu (Open folder, Edit details, Delete meeting; Regenerate summary moved next to "Written by…" in review 6), the Edit details dialog and the Delete dialog.
  - Record · Microphone blocked, and Processing · Transcription failed.
  - Two frames at the minimum window size (960 × 600): Record · Recording and Meeting · Minutes.
  - Every meeting screen has Export and More in its title row, and Minutes has Regenerate summary.
  - The meetings list has a "Transcript ready" row: Hiring sync: QA lead, 31 min. The list now shows 8 meetings and 5 h 35 min.
- **Window size (user decision):** the window is resizable, with a minimum of 960 × 600.
  - Below 1100 px wide, the sidebar becomes the `Sidebar rail` component (56 px, icons with tooltips), and Open folder moves into the More menu.
  - Content scrolls; the record controls never scroll away.
  - These rules are also on the Guidelines page.
- **Dialogs** dim the window with `color/bg/scrim`.
- **Flow (user decision, 2026-11-28):** transcribing → **transcript ready** → the user presses "Generate summary" → writing minutes → done. Tala never sends the transcript to Claude automatically.
- **Shell:** an "open plane" layout. The 232 px sidebar sits on the app background with a 1 px rule, and a Windows title bar runs across the top. The active nav item is a grey pill (`bg/pressed`).
- **Local components:** Title bar, Sidebar, Button (primary/secondary/ghost/destructive), Badge (7 tones), Field, Select, Textarea, Level meter, Checkbox.
- **Tala's signature element:** the two-track Me/Others timeline (who spoke when). It appears on the recording, transcript and audio views.
- **Tokens:** the screens use the design system's variables directly, because they're in the same file.
- **Taste style dealt:** `achromatic-ledger` (seed 842483327, saved in `.taste-skill/direction.json`).

## Pages in the .pen file

- `Component library`: the masters, as variant sets.
  - **Button:** variant × state (default, hover, pressed, focus, disabled, loading).
  - **Icon button** (variant × state) and **Tooltip**.
  - **Record button:** idle, recording, stopping, processing, disabled.
  - **Text field** (6 states) and **Textarea** (5).
  - **Checkbox:** unchecked, checked, focus, error. **Toggle:** off, on, focus, disabled.
  - **Select:** default, focus, open, disabled. **Search field:** empty, filled, focus.
  - **Level meter:** normal, silent, loud, no device.
  - **Recording timer** and **Progress bar** (determinate, indeterminate).
  - **Inline alert** and **Toast**, 4 tones each.
  - **Dialog**.
  - **Tab** and **Nav item:** default, hover, active, focus.
  - **Meeting row:** default, hover, selected.
  - **Transcript line** (me, others) and **Minutes section**.
  - **Empty state**, **Card**, **Divider**, **Wordmark** (3 sizes) and **App icon** (16, 24, 32, 48, 256). Each size is drawn by hand on whole pixels, not scaled. Phase 6 exports them at 1x to `frontend/resources/` (`icon.png` is the 256 px one; electron-builder makes the `.ico` from it).
- `Shell components`: Title bar, Sidebar, Badge.
- `Components`: every component and state as instances, with Light and Dark panels side by side.
- `Guidelines`: accent vs record red, one primary per view, status = colour + icon + words, speaker colours. Each rule has a Do and Don't example.
- **Review 1 gaps, closed on 2026-11-28:**
  - Destructive buttons use `danger/hover` and `danger/pressed`.
  - The Sidebar master is built from Nav item instances. Each screen picks its active item with `descendants: {"Nav <key>": {variant: {state: "active"}}}`.
  - The record buttons on the screens are Record button instances.
  - The theme switch and the speaker filter are Segmented control instances (variant `selected` 1/2/3, with labels and icons as overrides).
- **Review 5 (2026-11-28):**
  - **Click targets:** every interactive part is at least 32 px. Checkbox rows have 6 px of vertical padding. Tabs are 32 px tall. Search clear is 32×32. Toast close is an Icon button. Alert actions are 32 px tall.
  - **Disabled toggle:** the track is `bg/subtle` with a `border/input` outline (3:1).
  - **Screens now use component instances** for meeting rows (the Meeting row component now has square corners, a `border/subtle` bottom line and columns matching the list header), tabs, transcript lines, the empty state and the recording timer.
  - **Alert** has a new `layout` axis (compact or detailed). Detailed has a title, text and up to two buttons. It's used for No computer audio, Microphone blocked and Minutes failed.
- **Composed, not componentized (on purpose):** the minutes document and the Processing step list are page layouts built from text, bullets, tables, Progress and Badge. Phase 4 builds them from those pieces.
- **Overriding a badge inside a Meeting row:** `Update(row + "/" + badgeId, {variant: {tone}})`, then `Update(row + "/" + badgeId + "/" + labelId, {content})`. The badge and label IDs belong to the row's current variant.
- **Final critique (2026-11-28):** an independent agent reviewed all 25 screens against the taste skill's app-screen rules and scored them 6.5/10. All 3 must-fixes are done:
  - The sparkle mark became the two-lane mark (it read as the generic AI glyph).
  - Status pills were separated: solid Recording, outlined failures, neutral Transcript ready.
  - The Attendees field in the Edit dialog became a two-line textarea.
- **Critique should-fixes: all done on 2026-11-28 (review 6).**
  - **Wording:** the UI says "summary" everywhere, never "minutes". This was the user's decision. The first section inside the summary is "Overview".
  - **Speaker copy:** the Attendees helper now reads "Tala uses these names in the summary, for example for action items. The transcript shows Me and Others."
  - **Record order:** the consent checkbox sits above the record button. The disabled record label uses `text/muted`.
  - **Even cards:** the Record cards end level (Agenda and notes grows to fill), the Processing side column is plain with no card, and every Record variant has a "Sound check" heading.
  - **Signature and row actions:** the Summary side panel has a "Who talked" two-lane timeline with the talk split. The list has a trailing action column ("Write summary" on Transcript ready, "Retry" on Summary failed), and the Meeting row component has a hidden `Row action` button.
  - **Title row:** Copy summary, Export and More only. Open folder lives in the side panel's Files section and the More menu. Regenerate sits only next to "Written by…".
  - **Font:** Inter is kept. pen.dev can't render Segoe UI Variable, so the designs couldn't show it.
  - **Summary failed:** advice the user can act on, a "Settings" link, and Attendees in its side panel.
  - **Durations:** "22 min" in prose and lists; mm:ss (h:mm:ss for an hour or more) in mono for positions; the live timer is always h:mm:ss; timeline axes end on an even step.
  - **Transcript:** the card fills the window, and its timeline has a position marker.
  - *(nice)* The model is shown as "Claude Sonnet 5.5".
- **Design backlog (remaining nice-to-haves):**
  12. *(nice)* Settings › Your name is narrower than the other fields.
  13. *(nice)* Meetings · Empty: two buttons for one job, two different nouns, and a live search box with nothing to search.
  14. *(nice)* The first-run card's top edge jumps between steps, the step-3 icons repeat the checks, and its progress bar uses indigo.
- **API contract v1.0 states (2026-11-28):** 11 frames added to the light section, all copies of existing frames, and the dark section regenerated (36 frames). No tokens or components changed. Exports and names are in `docs/designs/INDEX.md`; what drives each one is in `docs/api-contract.md` §6.
  - **Record · Stopping:** Record button `stopping` variant; a **neutral** "Saving audio" pill with a loader icon (red is only for recording, indigo pills only for Transcribing and Writing summary); the timer dot turns muted and reads "Stopped"; meters go to `silent` with no fill (nothing is live after Stop).
  - **Record · No microphone** mirrors No computer audio: warning alert "Tala can't find a microphone", Your mic "Not found", the record note "Records computer audio only until a mic is found". Start stays enabled.
  - **Record · Mic silent** (`MIC_SILENT`, during a recording): warning alert "Your mic is silent" above the live card, Your mic meter `silent` with no fill and "No sound", an empty Me lane (the Computer audio meter stays live). Action: "Open sound settings" with the external-link icon, because it leaves Tala for Windows (`ms-settings:sound`). Buttons that open Tala's own Settings use the gear icon.
  - **Record · Disk full** (start refused): warning alert "This PC is almost out of space" with Open settings (output folder); the record button stays enabled with the note "Needs 2 GB free on this drive". Same tone as Microphone blocked, because both block the start.
  - **Processing · Transcribing (disk full):** the recording stopped on its own; a warning alert with no buttons sits above the steps, and transcription carries on as normal.
  - **Processing · Transcription failed (silent recording / no speech / recording interrupted / transcription interrupted):** none offers Use base model. Silent: Delete meeting + New recording. No speech: Open settings (language) + Try again. Recording interrupted: steps show "Recording stopped early" and "Not transcribed yet"; action "Transcribe now". Transcription interrupted: Try again only. The badge stays "Transcription failed" everywhere, so it matches the Meetings list, which only knows the status.
  - **First run · Check setup (downloading):** the Transcription check shows an indigo loader, "Downloading Whisper small · 45% of 484 MB", a progress bar and a note that setup can finish while it downloads. Finish setup stays enabled.
  - **Meeting · Regenerate failed:** the danger alert "Tala couldn't write a new summary" sits at the top of the summary card; the earlier summary stays below it with "Earlier summary · Written by…", and the Regenerate button is hidden (the alert's Try again replaces it). Status pill "Summary failed".
  - **Copy fix:** Summary failed now says Claude "didn't answer within 3 minutes" (`details.timeout_s` 180, shown in minutes).
- **Focus convention:** rings are drawn as a 2 px outer stroke without the gap. Code adds the gap: `outline: var(--focus-width) solid var(--color-border-focus); outline-offset: var(--focus-offset)`. This is documented as a rule on the Guidelines page.
- `Tokens`: Light and Dark swatch panels (each swatch with its HSL value and contrast ratio), type scale, spacing, radius, sizes and icons, elevation, and focus and motion.
