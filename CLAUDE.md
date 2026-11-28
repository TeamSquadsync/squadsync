# SquadSync

Team Builder + Skill Match with a bounded AI concierge, for a 24-hour hackathon.
`docs/SPEC.d` is the source of truth (the spec file is named `SPEC.d`, not `SPEC.md`).
Diagrams/brief: `docs/flow.png`, `docs/requirements.png-1.png`, `docs/requirements.png-2.png`.

## Repo layout

```
backend/
  requirements.txt
  app/
    main.py         FastAPI routes + serves web/ at /
    config.py       env settings (.env at repo root)
    db.py           picks the database, SQLite schema, connection, tx() helper
    db_mysql.py     MySQL schema + adapter (same execute/fetch interface, SQL translation, pool, lock)
    security.py     password hashing, bearer sessions
    matching.py     PURE deterministic matching + time formatting (no DB, no AI)
    repo.py         DB read helpers (users, projects, rosters)
    invitations.py  draft / approve / accept / decline / join logic
    tasks.py        tasks + star reputation (counted from approved tasks, never stored)
    meetings.py     meeting requests, Meet link, 15-minute reminders
    membership.py   a member leaves / the captain removes a member; the other side is notified
    join_requests.py  a student asks for an open role; the captain approves or rejects; both notified
    inbox.py        notify(): the one place that writes inbox notifications (each has a `route`)
    assistant.py    interpretation, the two tools, demo mode, result views
    gemini.py       small REST client for Gemini tool calling (replaceable)
    groq.py         same loop for Groq (OpenAI-style API); used when GROQ_API_KEY is set, wins over Gemini
    seed.py         fictional demo data + demo-only reset
    events.py       live sync: WebSocket clients + broadcast("something changed")
    push.py         FCM HTTP v1 delivery + device tokens (only active with FIREBASE_CREDENTIALS)
  tests/            pytest: matching unit tests, API tests, Phase 3 tests (QR, live sync, push)
  scripts/verify_phase1.py   checks against a RUNNING server
  scripts/browser_checks/    headless-Edge checks of the real web UI
web/                index.html, styles.css, app.js (vanilla, no build step)
android/            Kotlin shell + WebView (Phase 2)
docs/               SPEC.d, ARCHITECTURE.md (Mermaid diagrams), VERIFICATION.md, PRESENTATION.md
scripts/            check-all.ps1
README.md           setup, networking, demo accounts, 7-step walkthrough
```

## Run commands (Windows PowerShell, from repo root)

```powershell
# one-time setup
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements.txt

# run backend + web UI  ->  http://localhost:8000
backend\.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --reload

# every automated check (pytest + live API + 7 browser suites); needs the backend running
# (it resets DEMO data: with the shared DATABASE_URL in .env that is the live site's demo data.
#  To test without touching it, start a second server with DATABASE_URL= empty on another port
#  and run  .\scripts\check-all.ps1 -Url http://127.0.0.1:8001 )
.\scripts\check-all.ps1

# tests only
backend\.venv\Scripts\python -m pytest backend\tests -q
```

## Android (Phase 2)

```powershell
cd android
.\gradlew assembleDebug        # -> android\app\build\outputs\apk\debug\app-debug.apk
```

- Toolchain that builds today: JDK 25, Gradle 9.9.3 (wrapper), Android Gradle Plugin 9.5.3 (compiles Kotlin
  itself; do not add the kotlin-android plugin), compileSdk/targetSdk 36, minSdk 26.
- SDK lives at `%LOCALAPPDATA%\Android\Sdk`; `android/local.properties` (git-ignored) holds `sdk.dir=...`.
- Backend URL: `squadsync.backendUrl` in `android/gradle.properties` (default `http://10.0.2.2:8000`, the
  emulator's name for the laptop). Override per machine in `local.properties`, with `-Psquadsync.backendUrl=`,
  or at runtime in the "Server address" field on the app's sign-in screen (physical phone: laptop LAN IP).
  For a phone the backend must listen on all interfaces: `--host 0.0.0.0`.
- Cleartext http is allowed only by `app/src/debug/res/xml/network_security_config.xml`. Release builds use
  the https-only file in `src/main` and refuse a non-https `squadsync.releaseBackendUrl`.
- Files in `android/app/src/main/java/app/squadsync/android/`: `MainActivity` (toolbar, lock screen, locked-down
  WebView), `LoginActivity` (native sign-in), `ProfileActivity` (native profile + theme/biometric settings),
  `NativeBridge` (the only JS-callable methods), `SessionStore` (Keystore-encrypted token), `Biometrics`,
  `AppSettings`, `Api`.
- Bridge contract (`window.SquadSyncNative`, used in `web/app.js`): `getToken`, `getTheme`, `setTheme`,
  `openProfile`, `startVoice`, `confirmBiometric`, `onLogout`, `requireLogin`, `scanQr`, `saveOffline`,
  `notifyInbox`, `notify`, `pushStatus`. Native calls back into `window.onVoiceResult(text)`, `onVoiceError(msg)`,
  `onBiometricResult(ok, why)`, `onProfileChanged()`, `onQrResult(text)`, `onQrError(msg)`,
  `openInvitation(id)`.
  Add a method only when the web UI needs one; every method must go through `bridgeAllowed()`.
- WebView rules: navigation and every sub-request are limited to the backend origin; other https links open
  in the phone's browser; no file/content access. In the app the token never goes into localStorage.

## Phase 3 behaviour to keep

- **QR**: payload is `squadsync://join/<CODE>` everywhere (server SVG via `GET /api/projects/{id}/qr`, native
  bitmap on the offline pass). Scanning only reads the code; the web join page shows a preview and joining
  needs an explicit confirm. The server rechecks eligibility and capacity (`409` if the role was just filled).
- **Live sync**: `/ws`, first message `{"type":"auth","token":...}`. The `tell_open_clients` middleware in
  `main.py` broadcasts `{"type":"changed"}` after every successful write; messages carry no data. Clients
  re-fetch the current screen (only routes flagged `live` in `web/app.js`, never a form being edited).
  Polling (unread every 10 s, dashboard every 8 s) stays as the fallback.
- **Push**: the inbox row is written inside the approve transaction. FCM is an extra sent afterwards by
  `push.deliver_invitation`; a row becomes `channel='push'` only when FCM accepted it. Server needs
  `FIREBASE_CREDENTIALS`; the app needs the four `squadsync.firebase.*` values in `android/local.properties`
  (no `google-services.json`, no google-services plugin). Android notifications always carry a source label
  (`Remote push` / `Inbox update · not a remote push` / `Local test · not a remote push`).
- **Offline**: the web UI hands copies of loaded data to `OfflineCache` (`profile`, `pass`, `project`,
  `dashboard`), encrypted with the Keystore key and timestamped. When the page cannot load, `OfflineScreen`
  draws them natively with a last-synced label; it reloads on reconnect; sign-out deletes the cache.
  In the web UI, actions not in `WORKS_OFFLINE` are refused while `navigator.onLine` is false.
- Emulator QR testing: `%LOCALAPPDATA%\Android\Sdk\emulator
esources\Toren1BD.posters` has an added
  `poster squadsync` block showing `squadsync_qr.png` (FINPULSE-2026); original saved as `.posters.orig`.
  Start the emulator with `-camera-back virtualscene`.

Demo accounts: every seeded user has password `demo1234`; captain is `aarav@squadsync.demo`.
Reset demo data: `POST /api/demo/reset` (or the button on the sign-in screen).

## Team decisions (settle or extend the spec)

1. **Web UI**: vanilla HTML/CSS/JS served by FastAPI, no build step. Ignore the "React" label in the diagram.
2. **Live sync**: a FastAPI WebSocket pushes roster, invitation and dashboard changes to open clients, with
   polling as fallback. Correctness must never depend on it.
3. **Approval gate**: on Android, "Approve & send" asks for biometric confirmation through the native bridge
   before calling the server. On web it is an authenticated click plus a confirm step. The server stays the
   authority (auth check + idempotency key).
4. **Assistant result paths**: all roles covered -> *full proposal* with "why this person" explanations and a
   2-hour kickoff timeline inside the working window. Otherwise -> *near-miss view*: partial matches with exact
   overlap hours and % of the window, candidates who dropped out after a change, and uncovered roles with a
   suggested adjustment.
5. **Seed data**: fintech project is "FinPulse", join code `FINPULSE-2026`. Kabir = React developer, Saturday
   2–6 PM only (drops out when the day changes to Sunday). Rohan = partial match, Sunday 3–5 PM (2 h, 50%).
6. **Android offline cache** also keeps the user's active roster and team join code as an offline "pass".

## Design rules to keep

- Eligibility is computed by `matching.py` only. The AI interprets, calls tools, explains, drafts. Never let
  the model decide who is eligible or invent headcounts; all figures come from stored records.
- The assistant has exactly two tools: `find_team_matches`, `draft_invitations`. Sending is NOT a tool.
  Drafting creates no notification. Only `POST /api/invitations/{id}/approve` (authenticated captain) sends.
- Approve is idempotent: state change is `UPDATE ... WHERE status='draft'`; a repeat returns `already_sent`.
- Roster = `project_roles.filled_by`. Filling a role is `UPDATE ... WHERE filled_by IS NULL` inside
  `BEGIN IMMEDIATE`, so races for the last role have exactly one winner (loser gets 409).
- Times: day-of-week (0=Mon..6=Sun) + minutes since midnight, India Standard Time wall clock. Display via
  `matching.fmt_window`.
- Matching rule (shown in UI): a student qualifies for a role if they list every required skill; **full match**
  = available for the whole working window; **partial** = some overlap (shown separately with exact overlap);
  captain and existing members are excluded; one student fills at most one slot; prefer more distinct roles
  filled, then profile evidence + shared hours.
- Demo rows carry `is_demo=1`; the reset touches only those rows.
- Secrets live only in `.env` (git-ignored). Never put keys in `web/` or the Android source.

## Database: MySQL or SQLite (rules to keep)

- `DATABASE_URL=mysql://...` -> MySQL; empty -> SQLite file. Tests default to SQLite; set
  `SQUADSYNC_TEST_DATABASE_URL` to run them on MySQL (it DROPS every table before each test).
- Write every query ONCE, in sqlite3 style (`?` placeholders, `INSERT OR IGNORE`, rows read by name).
  `db_mysql.to_mysql` translates. Do not use `ON CONFLICT`, `RETURNING`, row index access (`row[0]`),
  `%` inside SQL text, or double-quoted SQL strings: they do not survive both databases.
- A schema change goes in BOTH `db.SCHEMA` (SQLite, plus `_migrate` for existing files) and
  `db_mysql.SCHEMA`. MySQL has no partial unique indexes: use a unique key with a nullable column.
- Catch `integrity_errors()` from `db.py`, never `sqlite3.IntegrityError` directly.
- All multi-step writes go through `tx()`, which allows one writer at a time on both databases.
- The deployed Render service runs on MySQL (`DATABASE_URL` set in Render's dashboard, not in
  `render.yaml`). The local `.env` points at the SAME database, so local actions and demo resets
  change the live site's data. `/api/health` shows `database` and, if the URL was ignored, why.
- Hosted database in use: TiDB Cloud Starter (MySQL-compatible). It compares text case-sensitively by
  default, so `email` and `join_code` carry `COLLATE utf8mb4_general_ci`; do the same for any new
  column that must ignore case. The write lock is named per database (`squadsync_write:<db>`).
- Every query is a network round trip (about 0.1 s). Do not query inside a loop over rows: fetch in
  one query (see `repo.project_dicts`). `db_mysql.keep_alive` (called by the 30 s loop in `main.py`)
  keeps idle connections open; opening one takes seconds.
- Browser checks must poll for a result (`wait` / `settles`), never sleep a fixed time after a click.
- `SUM()` is a Decimal in MySQL; the adapter converts it. Keep new aggregates going through `conn.execute`.

## Join requests (rules to keep)

- Table `join_requests` (in both schemas): `pending -> approved | rejected | withdrawn | expired`.
  One pending request per student per team (partial unique index on SQLite, `live` column on MySQL).
- Who may ask is decided by `matching.evaluate`: the student must list every required skill.
  Availability does NOT block a request; the fit (full / partial / none) is shown to the captain.
- `approve` needs `{"confirm": true}`, is captain-only, and fills the role through the same
  `_fill_role` as invitations and join codes, so the last place still has exactly one winner.
  A repeat returns `already_approved`.
- `_fill_role` closes requests it settles, whatever filled the role: other students waiting for that
  role become `expired` and are notified (`join_request_closed`); the new member's own waiting
  requests on that team become `withdrawn`.
- Every decision notifies the candidate in the same transaction (`join_request_approved`,
  `join_request_rejected`). Withdrawing notifies nobody. The captain's notice opens
  `#/project/:id/requests`.
- The dashboard has a `join_requests` count and list; exact-count checks include it.

## Leaving a team, removing a member (rules to keep)

- `POST /api/projects/{id}/leave` (the member) and `POST /api/projects/{id}/members/{user}/remove`
  (the captain). Both need `{"confirm": true}`. All logic is in `membership.py`.
- The slot is emptied with `UPDATE ... WHERE id = ? AND filled_by = ?` inside `tx()`, and the notice
  (`member_left` to the captain, `member_removed` to the member) is written in the same transaction.
  A repeat, or leave racing remove, gets 409 and notifies nobody.
- The captain can neither leave nor be removed.
- Removal by the captain changes the join code (the removed person knows the old one). A voluntary
  leave does not; they may rejoin while the role is open.
- Nothing is deleted: approved tasks and stars stay; unfinished tasks stay on the board with
  `assignee_left: true` for the captain to approve or remove. Someone off the team cannot submit a task.

## Tasks, stars and meetings (rules to keep)

- Stars: awarded only in `tasks.approve` by the captain, 1-5, for a `submitted` task, once (conditional
  update). Captain's own task: approved with `stars = NULL`. Approved tasks are never deleted.
  Reputation is always counted from `tasks`; do not add a stored total. It is shown as match evidence
  (`evaluate` adds a "Reputation: ..." line) and must not change eligibility or ranking.
- Meetings: member request -> `requested`; captain accepts -> `scheduled` (+ team notified) or declines.
  Captain's own request is `scheduled` at once. `meet_link` must match `https://meet.google.com/...`;
  it is pasted by a person (no Calendar API). `starts_at` is UTC; show it with `when_label` (IST).
- Reminders: `meetings.send_due_reminders` (background loop every 30 s in `main.py`, and on every inbox
  load) claims a meeting with `reminded_at` before notifying. One reminder per member per meeting.
- Every notification has a `route` (screen to open). Push sends each notification at most once
  (`push_tried`) with `route` and `note_id`. Android: `Notifier` opens the route; several notifications
  are grouped and the group opens `#/inbox`.
- New web routes: `#/project/:id/tasks`, `#/project/:id/meetings`, `#/user/:id`. Open `details.compose`
  forms and `[data-keep]` inputs with text stop live refresh from redrawing under the user.
- Demo history: seed project LabLink (finished) gives Kabir, Ananya, Meera and Rohan approved tasks.

## Visual design (keep it consistent)

- Direction: minimal / Swiss, chosen with the ui-ux-pro-max skill. Flat surfaces, hairline borders, teal
  brand (`--brand`) with amber only for "partial". **No gradients, glass, glow, purple, or emoji as icons.**
- Type: Outfit (headings) + Work Sans (text), self-hosted in `web/fonts/` because the Android WebView blocks
  every other origin. Never link Google Fonts or any CDN.
- All colours, radii, spacing and timings are tokens at the top of `web/styles.css`; the same colour values
  are in `android/app/src/main/res/values{,-night}/colors.xml`. Change both together.
- Icons are inline SVG with class `icon` (stroke 1.75). Section labels are `h2` (small spaced capitals).
- Motion: transform and opacity only; enter 260 ms, exit shorter, 40 ms stagger; `playEnter()` runs on real
  navigation only, never on live refreshes; everything is disabled under `prefers-reduced-motion`.
- Browser checks read `textContent` (not `innerText`) because headings are visually uppercased.

## Deployment

- `render.yaml` + `docs/DEPLOY.md`: one free Render web service serves API and web UI. Free plan sleeps and
  wipes the SQLite file on restart (demo data is re-seeded). Point the app at it with
  `squadsync.backendUrl=https://...` in `android/local.properties`.

## Docs to keep in step with the code

- Update `docs/VERIFICATION.md` counts and its "not verified" lists whenever checks change; keep the
  README walkthrough and `docs/ARCHITECTURE.md` matching the app.
- Never write "tested" for something that only compiled or only ran against a stand-in. VERIFICATION.md
  separates: automated, emulator (hand-driven), compiles only, needs a phone, needs credentials.

## Workflow

- Phases: 1 backend + web priority path · 2 Android shell + native features · 3 QR join, push + inbox, live
  sync, offline cache · 4 README, Mermaid diagrams, presentation outline, verification table.
- Commit locally at the end of each phase. Remote: `origin` = https://github.com/TeamSquadsync/squadsync
  (private, org members have read access). **Push only when the user asks for it.**
- Keep the code readable for a college hackathon team: small modules, few dependencies.
