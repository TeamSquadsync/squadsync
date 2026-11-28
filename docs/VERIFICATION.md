# Verification

What was actually checked, how, and what was not. Last full run: 28 November 2026.

Environment: Windows 11, Python 3.14, JDK 25, Android emulator (Pixel 6 profile, Android 15,
Google APIs image). **No physical phone was used.**

## Summary

| Status | Meaning | Count |
|---|---|---|
| ✅ Automated | A script in this repo checks it. Re-run with `.\scripts\check-all.ps1`. | 169 checks in 9 suites, all passing |
| 🟢 Emulator | Exercised by hand-driven commands on the Android emulator. Not a saved suite. | 21 areas, all passed |
| 🟡 Compiles only | Builds, but was never run. | 2 items |
| 📱 Needs a phone | Cannot be shown on an emulator. | 6 items |
| 🌐 Real services | Run against the real Firebase and Groq services with the team's keys. | 2, both passed |
| 🔑 Needs credentials | Needs a key the team has not supplied. | 1 item |
| ❌ Failed | | none open |

## ✅ Automated checks (repeatable)

| Suite | Command | Result |
|---|---|---|
| Backend tests | `python -m pytest backend\tests -q` | 54 passed |
| Live API checks: real server, real SQLite file | `python backend\scripts\verify_phase1.py` | 12 of 12 |
| Browser: main flow | `python backend\scripts\browser_checks\web_flow.py` | 22 of 22 |
| Browser: native bridge contract | `python backend\scripts\browser_checks\native_bridge.py` | 9 of 9 |
| Browser: QR, live sync, offline | `python backend\scripts\browser_checks\live_sync_qr_offline.py` | 14 of 14 |
| Browser: role filled after preview | `python backend\scripts\browser_checks\stale_join_preview.py` | 6 of 6 |
| Browser: tasks, stars, meetings | `python backend\scripts\browser_checks\tasks_meetings.py` | 19 of 19 |
| Browser: leaving and removing | `python backend\scripts\browser_checks\team_exit.py` | 16 of 16 |
| Browser: join requests | `python backend\scripts\browser_checks\join_requests.py` | 17 of 17 |

The browser checks drive the real web UI in headless Microsoft Edge at phone width.

### The behaviours the specification asks to be tested

| Behaviour | Result | Where it is checked |
|---|---|---|
| Saturday → Sunday: React pick changes from Kabir to Ananya, pitch stays Meera | ✅ | pytest, live API, browser, emulator |
| Partial overlap: Rohan, Sunday 3–5 PM, 2 hours, 50%, shown separately | ✅ | pytest, live API, browser, emulator |
| Kabir listed as dropped out after the day change | ✅ | pytest, live API, browser |
| Missing skill (Solidity): gap shown with a suggested adjustment | ✅ | pytest, live API, browser |
| Draft sends nothing: recipient's invitations and inbox stay empty, draft is not visible to them | ✅ | pytest, live API, browser |
| Duplicate approval: three simultaneous requests plus a retry send once | ✅ | pytest, live API |
| Unauthorised sending: no token 401, another student 403, recipient 403, no confirmation 400 | ✅ | pytest, live API |
| Acceptance updates roster, open roles and dashboard counts | ✅ | pytest, live API, browser |
| Pending invitation leaves the role open | ✅ | pytest, live API, browser |
| Two students race for the last role: one succeeds, the other gets 409 | ✅ | pytest (threads), live API (accept vs join code) |

### Other behaviour covered by automated checks

| Area | Covered |
|---|---|
| Matching rules | Captain and members excluded; one student never gets two roles; more roles filled wins; tie-break on profile evidence; split availability merges; shorter-window suggestion |
| Goal parsing (demo mode) | The specification's example sentence; day changes; time ranges |
| Profile, feed, discovery | Register, edit profile, feed filters, recommendations for a solo student |
| Projects | Create; captain edits roles and hours; non-captain refused |
| Invitations | Edit draft; decline leaves the role open and notifies the captain; re-invite after decline |
| Join by code | Invalid code; ineligible role refused; confirmation required; already a member; role filled after the preview opened |
| QR | Members get the QR, others are refused; a scanned code opens a preview, not a join; a non-team QR is rejected |
| Live sync | Socket authenticates, rejects a bad token, announces writes; another client updates about half a second after a change; polling takes over when the socket is down |
| Push bookkeeping | Device registration; push attempted once per approval; item marked "push" only when the service accepts it; dead tokens removed (FCM replaced by a stand-in) |
| Live assistant via Groq | Request format, tool loop, drafting from the proposal on screen, rate-limit retry, failure shown with demo mode offered (Groq replaced by a stand-in; the real service is covered below) |
| Demo reset | Fictional rows restored; a real account and its project survive |
| Tasks and stars | Only the captain assigns and approves; nothing can be approved before it is marked done; the assignee cannot award herself stars; stars must be 1 to 5; a second approval changes nothing; send-back reopens with no stars; a captain's own task earns none; approved tasks cannot be deleted; totals and history match on profile, roster and match suggestions |
| Meeting requests | Members only; past times and non-Meet links refused; a member's request waits for the captain and only the captain is told; accepting schedules it and notifies the team once; the captain's own request is scheduled at once; link can be added later; decline and cancel are reported |
| Sending a join request | Only for an open role and only with every required skill (403 otherwise); someone not free in the working hours may ask and the captain is shown that; one waiting request per team; members and the captain cannot ask; asking fills nothing; the captain gets one notice |
| What the captain reviews | The candidate's skills, preferred roles, experience, availability, stars and the match evidence; never their email; only the captain can list requests |
| Approving a join request | Captain only; needs a confirmation; fills the role once (a repeat reports already approved); the candidate gets one notice; a decided request cannot be changed |
| Rejecting and withdrawing | Rejection notifies the candidate with the captain's note and leaves the role open; the decision stays visible to them; they may ask again; withdrawing is silent and only for the candidate |
| Requests settled another way | When the role is filled, other waiting requests for it close and those students are told; a student who joins with the code has their own request closed without a notice |
| Two approvals for the last place at the same moment | Exactly one succeeds; one student is approved and the other is told the role was filled |
| Join requests in the web UI | A visitor sees which roles they may ask for and no join code; sending shows the request as waiting; the captain's notice opens the review screen with the profile; a new request appears by itself; the dashboard count matches its list; approve and reject ask first; each candidate sees the outcome |
| Leaving a team | Needs a confirmation; the role reopens; the captain gets one notice; a repeat is refused and tells nobody again; the join code is unchanged and the member can rejoin; the captain cannot leave |
| Removing a member | Captain only (outsider and member refused); needs a confirmation; the member gets one notice; the join code changes and the old one stops working; the removed member loses the team screens |
| What an exit keeps | Stars and approved tasks stay; unfinished tasks stay on the board marked as left; work finished before leaving can still be approved; someone off the team cannot mark a task done |
| Leave and remove at the same moment | Exactly one succeeds, the roster changes once, and exactly one notice is sent |
| Leaving and removing in the web UI | Remove shown only to the captain and never beside themselves; Leave shown only to members; both ask first and cancelling changes nothing; the other person's open screen updates by itself; the notice opens the project |
| Reminders | Sent to every member once, only for scheduled meetings starting within 15 minutes; a second check sends nothing |
| Push for tasks and meetings | Each notification is pushed at most once and carries the screen to open (FCM replaced by a stand-in) |
| Offline in the web UI | Banner shown; server actions refused with a message; screen reloads when back online |

## 🟢 Checked on the Android emulator (hand-driven)

Each row was observed on the emulator through `adb`, screenshots and the WebView's debug port.
These runs are not a saved test suite; repeating them means repeating the steps.

| Area | Observed |
|---|---|
| Native sign-in | Signs in; the WebView then shows the feed using the session handed over by the app |
| Session storage | Stored value on disk is ciphertext; sign-out removes it |
| Biometric unlock | Locks on cold start; stays locked on cancel; a (simulated) fingerprint unlocks; declining it at sign-in skips the lock |
| Biometric approval gate | *Approve & send* opens the system prompt; cancel leaves a draft on the server; fingerprint sends |
| WebView lockdown | A request to another site is blocked; navigating away from the backend is refused |
| Bridge surface | Exactly the thirteen documented methods are exposed |
| Task notification, app open | One notification, labelled as an inbox update merged with its push; tapping opened the Tasks screen |
| **Meeting push and reminder (real Firebase)**, app closed | *Meeting scheduled* arrived as a remote push, and *Reminder: starts in 10 minutes* followed within a minute |
| Tapping a notification from a closed app | A single notification opened its own screen (Tasks or Meetings); a stacked bundle of several opened the Inbox |
| Theme | Native toolbar and web content switch together; app stays unlocked on the same page |
| Native profile | Shows the account's data; saves to the server; rows keep their values after a theme switch |
| Voice | The button opens Android's speech recogniser (English, India); nothing is submitted automatically |
| Assistant in the app | Saturday → Sunday switch, partial match and dropout shown |
| QR camera scan | The camera decoded a real QR (placed in the emulator's virtual room); preview opened; join confirmed; server roster updated |
| Camera permission | Requested on first scan |
| In-app notification | A new invitation arrived live, labelled *Inbox update · not a remote push*; tapping opened that invitation |
| **Remote push (real Firebase)** | With the app closed, a notification labelled *Remote push* arrived; the server marked the item as pushed; tapping it opened that invitation |
| Local test notification | Shown, labelled *Local test · not a remote push* |
| Notification permission | Requested once after sign-in (Android 13+) |
| Offline restart | Offline screen shows team pass (role, roster, join code, QR), profile and last project with a last-synced time; cache files on disk are ciphertext |
| Reconnect | Reloads by itself when the connection returns |
| Offline mid-session | Banner shown; opening another screen says it needs a connection |
| Expired session | Returns to the native sign-in |
| Sign-out | Deletes the offline cache and clears notifications |

Limits of emulator evidence: fingerprints are simulated touches, the camera looks at a virtual
room, and the network is the emulator's link to the laptop.

### Bugs found by this testing and fixed

| Bug | Found by | Fix |
|---|---|---|
| Switching theme on the native profile screen set every availability row's day to Saturday | Emulator | Row spinners no longer restore view state; the slot list is the single source of truth |
| Opening the app from a notification could show an error card instead of the invitation | Emulator, real push | Screen loads now run one at a time; only real network failures show the connection message |
| Opening a screen while offline showed a raw "Failed to fetch" | Emulator | Plain message; loads when back online |
| The same task produced two notifications (a push and an inbox update) when the app was open | Emulator, real push | Both now share one ID, so one replaces the other |
| Tapping a stacked bundle of notifications opened the app on the wrong screen | Emulator, real push | The bundle now opens the Inbox |

## 🌐 Checked against real services

| Service | How | Result |
|---|---|---|
| Firebase Cloud Messaging | Emulator, app closed, captain approves an invitation | Push arrived labelled *Remote push*; tapping opened the invitation |
| Groq (`openai/gpt-oss-120b`, free tier) | `python backend\scripts\verify_live_assistant.py` against the running server | 14 of 14 |

What the Groq run showed: the model called `find_team_matches` with the right roles and hours, left
out the role the captain covers, reran for Sunday when told "make it Sunday instead", drafted only
when asked, and when told to send replied that the captain must approve. Names, overlaps and the
missing-skill gap all came from the app's matching. Answers took 1.5 to 2 seconds.

This check is not part of `check-all.ps1`: it spends the key's free quota and a model's wording
can vary from run to run. The browser checks force demo mode for the same reason.

Two problems found on the first real run, both fixed: the model re-searched with the wrong day
when asked to draft, and five quick requests exhausted the free tier's 8,000 tokens per minute.
The app now tells the model what is on screen, asks for minimal reasoning, and waits and retries
once on a short rate limit.

## ☁️ Checked on the deployed server

The backend is deployed on Render at <https://squadsync-p4n4.onrender.com>. Against that address:

| Check | Result |
|---|---|
| Live API checks (`verify_phase1.py`) | 12 of 12 |
| Browser suites (main flow, bridge, QR + live sync + offline, stale preview) | 22, 9, 14 and 6: all pass |
| Live sync over the secure WebSocket | another client updated 0.6 to 0.8 seconds after a change |
| Live assistant through Groq (`verify_live_assistant.py`) | 14 of 14, answers in about 1.3 seconds |
| Android app built for this address, on the emulator | signs in over HTTPS, loads the feed and fonts, live socket connected, other sites blocked |

Not configured on the deployed server: Firebase push (no secret file uploaded), so invitations arrive
as inbox updates there.

## 🗄️ Checked on MySQL

Run against a real MySQL 8.4.6 server on the development laptop.

| Check | Result |
|---|---|
| All 42 backend tests with `SQUADSYNC_TEST_DATABASE_URL` pointing at MySQL | 42 of 42 |
| The app started on MySQL (`/api/health` reports `"database":"mysql"`), then every live and browser suite | 12, 22, 9, 14, 6 and 19: all pass |
| Two students racing for the last role, and duplicate approval (the concurrency cases) | Pass on MySQL |
| Data survives a server restart | An account created before the restart signed in afterwards; demo data was not duplicated |
| `copy_sqlite_to_mysql.py` | 63 rows copied, every table's row count matched, a copied account signed in, new rows continued from the right ids; refuses a non-empty target without `--replace` |
| Encrypted connection | Verified against the server's own CA; a wrong CA was refused |

### Checked on a hosted database (TiDB Cloud Starter, MySQL-compatible)

Run from the development laptop against a hosted cluster in Singapore, over TLS verified against
public certificate authorities.

| Check | Result |
|---|---|
| All 42 backend tests with `SQUADSYNC_TEST_DATABASE_URL` pointing at a separate test database on the cluster | 42 of 42 (about 13 minutes: every query crosses the internet) |
| The local server started on the hosted database, then `scripts\check-all.ps1` | All 7 groups pass: 42, 12, 22, 9, 14, 6 and 19 |
| Both of the above running at the same time on one cluster | Pass. The write lock is named per database, so they do not block each other |

Three things this run found and fixed: TiDB compares text case-sensitively by default (emails and
join codes now state a case-insensitive collation); the write lock's name was shared across the
whole server; idle connections were closed by the host, so the next request waited several seconds
to reconnect (the server now refreshes its idle connections every 30 seconds).

Measured from the laptop: about 0.1 s per query, 0.7 to 1.2 s for a typical screen request, about
3.5 s to open a new connection. From Render's servers it is slower: see the next section.

### Checked on the deployed app (Render + TiDB Cloud)

| Check | Result |
|---|---|
| `https://squadsync-p4n4.onrender.com/api/health` | Reports `"database":"mysql"` |
| `verify_phase1.py` against the deployed address (includes duplicate approval and the last-role race) | 12 of 12 |
| Sign-in with an uppercase email, lowercase join code, the five demo projects | Pass |
| Request times from the laptop to the deployed app | Sign-in about 1.6 s, profile and inbox about 1.1 s, project list about 1.5 s, join-code lookup 2.0 to 2.5 s (on SQLite these were about 0.5 s) |

Not checked on the deployed app: the five browser suites (they were run against a local server on
the same hosted database), the Android app after the switch, and data surviving a Render restart
(it follows from the data being in TiDB, but nobody restarted the service to watch it).

### Join requests: where it was checked

The seven backend tests for this feature pass on SQLite and on the hosted MySQL-compatible test
database (with the core API and membership tests, since filling a role changed). The 17 browser
checks and the full `check-all.ps1` run (9 groups, 169 checks) were run against a local server on
SQLite, to leave the live site's data alone. Not checked: this feature in the Android app, and
push delivery of the new notices through real Firebase.

### Leaving and removing: where it was checked

The five backend tests for this feature pass on SQLite and on the hosted MySQL-compatible test
database. The 16 browser checks and the full `check-all.ps1` run were run
against a local server on SQLite, not against the live site's database, to leave its data alone.
Not checked: this feature in the Android app, and push delivery of the two new notices through
real Firebase (they use the same path as every other notice).

## 🟡 Compiles only

| Item | State |
|---|---|
| Release build | `.\gradlew assembleRelease` succeeds and produces an **unsigned** APK. It was never installed or run. Its packaged network config was inspected and allows HTTPS only; a non-HTTPS release URL fails the build. |
| Gemini client (`backend/app/gemini.py`) | Written; shares the tool loop design with the Groq client, which is verified. The Gemini client itself has never been executed, against Google or a stand-in. |

Limits of the new features, stated plainly: the Meet link is pasted in by a person (the app does not
create Google Meet rooms), and nobody has joined a real Meet call from the app. On the deployed server
push is not configured, so reminders there appear in the inbox and while the app is open.

## 📱 Needs a physical phone

| Item | Why |
|---|---|
| Speaking a goal and getting a transcript | An emulator has no usable microphone path here; only "the recogniser opens" was seen. |
| Real fingerprint or face sensor | Emulator touches are simulated. |
| Scanning a QR shown on a real laptop screen | Emulator camera sees a virtual scene. Glare, distance and focus are untested. |
| Reaching the backend over Wi-Fi with the **Server address** field | Only the emulator address `10.0.2.2` was used. Firewall and network isolation are untested. |
| Push delivery on a real device | Manufacturers' battery savers can delay or drop pushes to closed apps. |
| Two phones at once (captain and joiner) | One emulator was used, signing in as each account in turn. |

## 🔑 Needs credentials

| Item | What is needed | What happens without it |
|---|---|---|
| Live assistant through **Gemini** | `GEMINI_API_KEY` in `.env` (and no Groq key) | Not needed while Groq is used. If the team switches to Gemini, expect the first run to need a fix. |

Firebase and Groq keys were supplied during development and both were verified (see above). A team
member running the project needs their own copies of those settings. On the free Groq tier, about
three assistant requests a minute are safe; changing the day with the on-screen controls uses no
model request at all.

## Not built

| Item from the specification | State |
|---|---|
| Signed release APK | Not produced; needs a signing key and an HTTPS backend. |
| Deployment | The backend runs locally. See the README and architecture notes for what a hosted setup needs. |
