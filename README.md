# SquadSync

Team Builder + Skill Match with a bounded AI concierge, built for a 24-hour hackathon.

Students publish skills and availability, browse projects, and join teams. A captain tells the
assistant what the team is missing; the app finds students whose skills **and hours** actually fit,
explains why, drafts invitations, and sends nothing until the captain approves.

- **Android app** (Kotlin): native sign-in, biometric unlock and approval, voice input, QR camera
  scanning, notifications, offline cache. It shows the shared web UI inside a locked-down WebView.
- **Web UI** (HTML, CSS, vanilla JavaScript, no build step): feed, filters, project pages, forms,
  dashboard, assistant, invitations, inbox. The same files run in a desktop browser.
- **Backend** (Python, FastAPI, MySQL): one database for both clients. SQLite is the zero-setup
  fallback for local runs and tests. A change made on one client
  shows up on the other.

Once a team exists, two more features keep it working:

- **Tasks and star-based reputation.** The captain assigns tasks; a teammate marks one done; the captain
  approves it with 1 to 5 stars. Stars build a contribution history that is shown on profiles, team
  rosters and match suggestions, so future teammates can judge reliability.
- **Meeting requests.** Any teammate can ask for a Google Meet session (project update, discussion or
  task review). The captain accepts or declines, the team is notified, and everyone gets a reminder
  15 minutes before.
- **Join requests.** A student can ask the captain for an open role from the project page. The captain
  reviews their profile, skills, availability and stars, then approves or rejects, and the student is
  notified either way. Only students who list every required skill can ask.
- **Leaving and removing.** A member can leave a team and the captain can remove a member, each after
  a confirm step. The other side is notified at once and the role opens again. Earned stars are kept.
  When the captain removes someone, the team's join code and QR change so the old ones stop working.

**Live demo:** <https://squadsync-p4n4.onrender.com> (free hosting: the first visit after a quiet spell
takes up to a minute to wake). It runs on a hosted MySQL-compatible database (TiDB Cloud), so accounts
and teams are kept across restarts; `/api/health` on that address reports `"database":"mysql"`. ·
**Android app:** download `SquadSync.apk` from the repository's
[Releases](https://github.com/TeamSquadsync/squadsync/releases/latest) page.

More detail: [deploying and sharing the app](docs/DEPLOY.md) · [architecture and diagrams](docs/ARCHITECTURE.md) ·
[verification table](docs/VERIFICATION.md) · [presentation outline](docs/PRESENTATION.md) ·
[specification](docs/SPEC.d)

## Contents

1. [What you need](#1-what-you-need)
2. [Run the backend and web UI](#2-run-the-backend-and-web-ui)
3. [Run the Android app](#3-run-the-android-app)
4. [Networking: emulator and physical phone](#4-networking-emulator-and-physical-phone)
5. [Configuration](#5-configuration)
6. [Demo accounts](#6-demo-accounts)
7. [The 7-step demo walkthrough](#7-the-7-step-demo-walkthrough)
8. [Run the checks](#8-run-the-checks)
9. [How it works, in short](#9-how-it-works-in-short)
10. [Troubleshooting](#10-troubleshooting)

## 1. What you need

| Tool | Version used to build and test | Needed for |
|---|---|---|
| Windows + PowerShell | Windows 11 | all commands below |
| Python | 3.14 (3.11 or newer should work) | backend, tests |
| JDK | 25 (17 or newer) | Android build |
| Android SDK | platform 36, build-tools 36.0.0 | Android build (Android Studio installs it) |
| Microsoft Edge or Chrome | any recent | browser checks only |

Gradle is not installed separately; the wrapper in `android/` downloads Gradle 9.9.3 on first use.

## 2. Run the backend and web UI

All commands run in **Windows PowerShell from the repository root**.

**One-time setup**

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements.txt
Copy-Item .env.example .env
```

**Start it**

```powershell
backend\.venv\Scripts\python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --reload
```

Open <http://localhost:8000>. The sign-in page lists the demo accounts.

- `--host 0.0.0.0` lets a phone or emulator reach the server. Use `--host 127.0.0.1` if only this
  computer should.
- The database is created at `backend\data\squadsync.db` and filled with fictional demo data on
  first start.
- With no AI key in `.env` the assistant runs in a clearly labelled **demo mode** (see
  [Configuration](#5-configuration)).

**In VS Code**

1. *File → Open Folder* and choose the repository folder.
2. Install the **Python** extension when prompted.
3. `Ctrl+Shift+P` → *Python: Select Interpreter* → choose `backend\.venv\Scripts\python.exe`.
4. Open a terminal (`` Ctrl+` ``) and run the *Start it* command above.
5. To use the debugger instead, create `.vscode\launch.json` (this folder is git-ignored) with:

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "SquadSync backend",
      "type": "debugpy",
      "request": "launch",
      "module": "uvicorn",
      "args": ["app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"],
      "cwd": "${workspaceFolder}"
    }
  ]
}
```

## 3. Run the Android app

**From Android Studio**

1. *File → Open* and choose the **`android`** folder (not the repository root).
2. Wait for the Gradle sync. Android Studio writes `android\local.properties` with your SDK path.
3. Start the backend (section 2).
4. Pick an emulator or a connected phone and press **Run ▶**.

**From PowerShell**

```powershell
cd android
.\gradlew assembleDebug
```

The debug APK is written to:

```
android\app\build\outputs\apk\debug\app-debug.apk
```

Install it on a running emulator or a phone with USB debugging:

```powershell
& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r app\build\outputs\apk\debug\app-debug.apk
```

If you build without Android Studio, create `android\local.properties` yourself with one line,
using forward slashes:

```properties
sdk.dir=C:/Users/YOUR_NAME/AppData/Local/Android/Sdk
```

## 4. Networking: emulator and physical phone

The app needs the address of the computer running the backend. `localhost` on a phone means the
phone itself, so it never works.

### Android emulator

Nothing to configure. The debug build points at `http://10.0.2.2:8000`, which is the emulator's
name for "the computer I am running on".

### Physical phone

1. Put the phone and the laptop on the **same Wi-Fi network**.
2. Find the laptop's address:

   ```powershell
   (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -eq 'Dhcp' }).IPAddress
   ```

3. Start the backend with `--host 0.0.0.0` (as in section 2).
4. The first time, Windows asks whether Python may accept connections: choose **Allow** for private
   networks. If you missed the prompt, run this once in PowerShell **as Administrator**:

   ```powershell
   New-NetFirewallRule -DisplayName "SquadSync backend" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
   ```

5. On the app's sign-in screen, type the address into **Server address**, for example
   `http://192.168.1.23:8000`, then sign in. The app remembers it.

To bake an address into the build instead, add this to `android\local.properties` and rebuild:

```properties
squadsync.backendUrl=http://192.168.1.23:8000
```

College and public Wi-Fi often block devices from reaching each other. If the phone cannot connect,
use the laptop's mobile hotspot.

### Debug and release builds

Plain `http://` is allowed **only in debug builds** (`app/src/debug/res/xml/network_security_config.xml`).
Release builds allow `https://` only, and the build fails if `squadsync.releaseBackendUrl` does not
start with `https://`.

## 5. Configuration

Nothing here is required to run the demo. Secrets live only in git-ignored files.

**`.env` in the repository root** (copied from `.env.example`)

| Setting | Effect when empty | Effect when set |
|---|---|---|
| `GROQ_API_KEY` | not used | Assistant uses Groq (free key at <https://console.groq.com/keys>). Wins if both keys are set. |
| `GEMINI_API_KEY` | not used | Assistant uses Gemini. |
| *(neither key)* | Assistant runs in demo mode: a deterministic parser reads the goal. Matching, drafting, approval and the database are the real ones. | |
| `GROQ_MODEL`, `GEMINI_MODEL` | defaults `openai/gpt-oss-120b`, `gemini-2.5-flash` | another model that supports tool calling |
| `FIREBASE_CREDENTIALS` | No remote push. The in-app inbox still works. | Path to a Firebase service-account JSON kept **outside** the repo. |
| `SQUADSYNC_DEMO` | — | `1` (default) seeds demo data and enables the demo reset. `0` for a non-demo deployment. |
| `DATABASE_URL` | The app uses a SQLite file (below). Nothing to install. | `mysql://user:password@host:3306/name?ssl=true` makes the app use **MySQL**. Tables are created on first start. |
| `SQUADSYNC_DB` | `backend\data\squadsync.db` | another SQLite file (only used when `DATABASE_URL` is empty) |

The web UI always shows which assistant mode is active. If the live provider fails, the error is
shown and demo mode is offered as an explicit choice.

**`android\local.properties`** (git-ignored)

| Setting | Purpose |
|---|---|
| `sdk.dir` | Android SDK location |
| `squadsync.backendUrl` | Backend for debug builds (default `http://10.0.2.2:8000`) |
| `squadsync.firebase.projectId`, `.appId`, `.apiKey`, `.senderId` | Push. Copy from Firebase's `google-services.json`; the comments in `android\gradle.properties` say which field is which. Leave out to build without push. |

**Using MySQL**

1. Create a MySQL 8 database (a hosted one, or MySQL installed on your machine) and note its host,
   port, user, password and database name.
2. Put `DATABASE_URL=mysql://user:password@host:3306/name?ssl=true` in `.env`. If the host gives you
   a `ca.pem` file, use `?ssl_ca=C:/path/to/ca.pem` in place of `?ssl=true`.
3. Start the backend. It creates the 12 tables and the demo data. `http://localhost:8000/api/health`
   then reports `"database": "mysql"`.
4. To bring existing accounts and projects across from the SQLite file:
   `backend\.venv\Scripts\python backend\scripts\copy_sqlite_to_mysql.py`

The same code runs on both databases. Every query is written once; `backend/app/db_mysql.py` holds
the MySQL table definitions and adapts the few places where the two differ.

**Turning on remote push**

1. Create a Firebase project and add an Android app with package `app.squadsync.android` (free plan).
2. *Project settings → Service accounts → Generate new private key*. Save the file outside the repo
   and point `FIREBASE_CREDENTIALS` at it.
3. Copy the four values into `android\local.properties`, rebuild the app, restart the backend.

The app does not use `google-services.json` or the google-services Gradle plugin, so no Firebase
file is ever in the repository.

## 6. Demo accounts

All accounts are fictional. **Password for every account: `demo1234`**

| Name | Email | Why they are in the demo |
|---|---|---|
| Aarav Mehta | `aarav@squadsync.demo` | Captain of FinPulse. Already covers Python/backend. |
| Kabir Malhotra | `kabir@squadsync.demo` | React developer, **Saturday 2–6 PM only** |
| Ananya Iyer | `ananya@squadsync.demo` | React developer, **Sunday 2–6 PM only** |
| Meera Nair | `meera@squadsync.demo` | Pitch, free for **both** sessions |
| Rohan Verma | `rohan@squadsync.demo` | React, **Sunday 3–5 PM**: the partial match (2 hours, 50%) |
| Zoya Khan | `zoya@squadsync.demo` | Pitch + design, other hours. A second student for the "last role" race. |
| Dev Kapoor | `dev@squadsync.demo` | Captain of CampusCart |
| Sara Thomas | `sara@squadsync.demo` | Designer, member of GreenGrid |
| Ishaan Rao | `ishaan@squadsync.demo` | Captain of GreenGrid |
| Neha Joshi | `neha@squadsync.demo` | Captain of ChainLedger, which needs **Solidity**: the skill no student lists |

Projects: **FinPulse** (fintech, join code `FINPULSE-2026`), CampusCart, GreenGrid, ChainLedger.

**Reset the demo** at any time, without touching accounts or projects you created yourself:

```powershell
Invoke-RestMethod -Method Post http://localhost:8000/api/demo/reset
```

or use **Reset demo data** on the web sign-in page. The reset signs every demo account out.

## 7. The 7-step demo walkthrough

Setup: backend running, the app on a phone or emulator, a browser on the laptop. Reset the demo
first. On the phone, enrol a fingerprint in Android settings beforehand if you want to show the
biometric steps.

| # | Where | Do this | What to point out |
|---|---|---|---|
| 1 | Android | Tap **Fill demo captain** → **Sign in**. Choose **Turn on** for fingerprint unlock. Open **FinPulse** under *My teams*. | Native sign-in. The project shows goal, captain, roster, two open roles and Saturday 2–6 PM. |
| 2 | Android | **Find teammates**. Type or tap **Speak**: *"I already handle Python and backend. Find a frontend developer and a pitch teammate for Saturday from 2 to 6 PM."* → **Find matches**. | Full proposal: **Kabir** (frontend) and **Meera** (pitch), each with "Why this person?" from real profile facts, plus a 2-hour kickoff plan. |
| 3 | Android | Under *What I understood*, change **Day** to **Sunday** → **Run again with these**. | The React pick changes to **Ananya**. **Meera** stays. **Rohan** appears as a partial match: Sunday 3–5 PM, 2 hours, 50%. **Kabir** is listed as dropped out. |
| 4a | Android | Untick Meera, keep Ananya. **Draft invitations for ticked people**. | "Drafts created: 1 · sent: 0". |
| 4b | Web | In the browser, sign in as **Ananya**. Open *Invitations* and *Inbox*. | Both are empty: a draft notifies nobody. |
| 4c | Android | **Review & approve** → edit the message if you like → **Approve & send** → confirm with fingerprint. | The only step that sends. Tapping twice still sends once. |
| 4d | Web | Still as Ananya: the invitation appears by itself. Open it → **Accept and join**. | Live update, no refresh needed. |
| 5 | Android | Open **FinPulse → Captain dashboard**. | Team size 2, filled roles 2, open roles 1 (Pitch lead), pending 0. Each number jumps to its records. |
| 6a | Web | Sign out, sign in as **Aarav**, open **FinPulse**. | The team QR and join code `FINPULSE-2026`. |
| 6b | Android (second account) | Menu ⋮ → **Sign out**. Sign in as **Meera**. Menu ⋮ → **Scan team QR**, point at the QR on the laptop. | Preview with the team name and open roles. Only roles she qualifies for can be chosen. |
| 6c | Android | Choose **Pitch lead**, tick the confirmation, **Join team**. | Roster shows three people on both clients. The server rechecks that the role is still open. |
| 7 | Android | Turn on airplane mode. Close the app from recents and open it again. | *You are offline* with a last-synced time: team pass (role, roster, join code, QR), profile and last project. Server actions are disabled. Turn airplane mode off and it reloads by itself. |

With one phone, step 6 uses the same phone signed in as Meera. With two phones, keep Aarav on the
first and sign Meera in on the second.

Extra moments worth showing if there is time:

- **Missing skill.** As Aarav, ask for *"a React developer and a Solidity developer for Sunday 2 to 6 PM"*.
  The near-miss view shows the gap and suggests an adjustment.
- **Push.** With Firebase configured, close the app on Meera's phone and approve an invitation to her.
  A notification labelled *Remote push* arrives; tapping it opens that invitation.
- **Typed code fallback.** *Join with code* → `FINPULSE-2026` does the same as scanning.
- **Stars.** As Aarav, open **FinPulse → Tasks and stars**, assign a task to a teammate. They tap
  **Mark as done**; you approve it with stars. Tap their name on the roster to see the history.
  The demo students already have a history from a finished project, LabLink.
- **Meetings.** As a teammate, open **FinPulse → Meetings → Request a meeting**. As Aarav, paste a
  Meet link and tap **Accept and schedule**. Set it 10 minutes ahead to see the reminder arrive.

## 8. Run the checks

Start the backend, then from the repository root:

```powershell
.\scripts\check-all.ps1
```

If PowerShell refuses to run scripts:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\check-all.ps1
```

It runs, and prints a pass/fail summary for:

| Check | Command it runs | Needs |
|---|---|---|
| Backend tests | `python -m pytest backend\tests -q` | nothing running |
| *(separate)* Live AI check | `python backend\scripts\verify_live_assistant.py` | backend, an AI key. Not part of `check-all`: it spends free quota. |
| Live API checks | `python backend\scripts\verify_phase1.py` | backend |
| Browser checks (5 scripts) | `python backend\scripts\browser_checks\*.py` | backend, Edge or Chrome |

The live and browser checks reset the demo data. Results and what they cover are in
[docs/VERIFICATION.md](docs/VERIFICATION.md).

## 9. How it works, in short

**Matching is done by code, not by the AI.** A student qualifies for a role when their profile
lists every skill the role requires. They are a *full match* if they are available for the whole
working session, and a *partial match* if they overlap only part of it; partial matches are shown
separately with the exact overlap. The captain and current members are excluded, one student fills
at most one role, and the combination that fills the most roles wins. All times are India Standard
Time. The rule is shown in the app under *How matching works*.

**The assistant is bounded.** It has two tools: `find_team_matches` and `draft_invitations`.
Sending is not a tool. Only an authenticated captain's *Approve & send* sends, and repeating it
sends nothing more.

**Stars cannot be gamed from the client.** Only a captain can award them, only for a task the
teammate has marked done, never for their own task, and only once per task. Reputation is not a
stored number: it is counted from approved tasks each time, so it always matches the history shown.
It is displayed next to match suggestions as evidence and does not change who is suggested.

**Meetings and Google Meet.** The app stores and shares a Meet link; a person creates it. The form
links to Google Meet's "new meeting" page, and the link is pasted back in. Creating links
automatically would need each user to grant the app access to their Google Calendar, which this
prototype does not ask for. Reminders are sent by the server 15 minutes before the start. With push
configured they reach a closed app; without it they appear in the inbox and as a notification while
the app is open. On free hosting that sleeps, a reminder is sent as soon as anyone next opens the app.

**Shared state.** Android and web use the same API and database. A WebSocket tells open clients
that something changed and they re-fetch; polling covers a dropped socket.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for diagrams and the security notes.

### Repository layout

```
backend/app/        FastAPI app: routes, matching, assistant, invitations, tasks, meetings, push, live sync, seed data
backend/tests/      pytest suites
backend/scripts/    live API checks and browser checks
web/                index.html, styles.css, app.js, fonts/ (self-hosted Outfit and Work Sans)
render.yaml         one-click backend deployment on Render (see docs/DEPLOY.md)
android/            Kotlin app (open this folder in Android Studio)
docs/               specification, diagrams, verification, presentation outline
scripts/            check-all.ps1
```

## 10. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| App shows *Can't reach the SquadSync server* | Backend not running, started without `--host 0.0.0.0`, wrong **Server address**, firewall, or phone and laptop on different networks. |
| `SDK location not found` when building | `android\local.properties` is missing `sdk.dir`. Open the project in Android Studio once, or add the line from section 3. |
| Fingerprint option is missing | No fingerprint or face is enrolled on the phone. Enrol one in Android settings; the app's settings screen has a shortcut. |
| **Speak** does nothing useful | The phone has no speech recogniser, or no microphone access. Typing always works. |
| No push notification | Push needs Firebase on both server and app (section 5), notifications allowed for the app, and the phone signed in once after setup. The inbox works regardless. |
| Assistant says *The live assistant failed* | Wrong key, no internet, or the free tier's rate limit (Groq: about three requests a minute). Wait a few seconds and retry, or use the offered demo mode. Changing the day with the on-screen controls never calls the model. |
| Signed out after a reset | Expected: resetting demo data ends demo sessions. Sign in again. |
| `Can't connect to MySQL server` on start | Wrong host, port or password in `DATABASE_URL`, the database does not exist yet, or the host requires `?ssl=true` / `?ssl_ca=...`. |
| Port 8000 already in use | Another copy of the backend is running. Stop it, or use `--port 8001` and that port in the app's server address. |
