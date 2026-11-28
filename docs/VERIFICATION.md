# Verification

What was actually checked, how, and what was not. Last full run: 28 November 2026.

Environment: Windows 11, Python 3.14, JDK 25, Android emulator (Pixel 6 profile, Android 15,
Google APIs image). **No physical phone was used.**

## Summary

| Status | Meaning | Count |
|---|---|---|
| ✅ Automated | A script in this repo checks it. Re-run with `.\scripts\check-all.ps1`. | 96 checks in 6 suites, all passing |
| 🟢 Emulator | Exercised by hand-driven commands on the Android emulator. Not a saved suite. | 21 areas, all passed |
| 🟡 Compiles only | Builds, but was never run. | 2 items |
| 📱 Needs a phone | Cannot be shown on an emulator. | 6 items |
| 🔑 Needs credentials | Needs a key the team has not supplied. | 1 item |
| ❌ Failed | | none open |

## ✅ Automated checks (repeatable)

| Suite | Command | Result |
|---|---|---|
| Backend tests | `python -m pytest backend\tests -q` | 33 passed |
| Live API checks: real server, real SQLite file | `python backend\scripts\verify_phase1.py` | 12 of 12 |
| Browser: main flow | `python backend\scripts\browser_checks\web_flow.py` | 22 of 22 |
| Browser: native bridge contract | `python backend\scripts\browser_checks\native_bridge.py` | 9 of 9 |
| Browser: QR, live sync, offline | `python backend\scripts\browser_checks\live_sync_qr_offline.py` | 14 of 14 |
| Browser: role filled after preview | `python backend\scripts\browser_checks\stale_join_preview.py` | 6 of 6 |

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
| Live assistant via Groq | Request format, tool loop, failure shown with demo mode offered (Groq replaced by a stand-in) |
| Demo reset | Fictional rows restored; a real account and its project survive |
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
| Bridge surface | Exactly the twelve documented methods are exposed |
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

## 🟡 Compiles only

| Item | State |
|---|---|
| Release build | `.\gradlew assembleRelease` succeeds and produces an **unsigned** APK. It was never installed or run. Its packaged network config was inspected and allows HTTPS only; a non-HTTPS release URL fails the build. |
| Gemini client (`backend/app/gemini.py`) | Written; shares the tool loop design with the Groq client. It has never been executed, against Google or a stand-in. |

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
| Live assistant against the real service | `GROQ_API_KEY` or `GEMINI_API_KEY` in `.env` | The assistant runs in labelled demo mode. With a key, the first real run may need a fix: neither provider has been called for real. |

Firebase credentials were supplied during development, and real push was verified with them (see
the emulator table). A team member running the project needs their own copy of those settings.

## Not built

| Item from the specification | State |
|---|---|
| Signed release APK | Not produced; needs a signing key and an HTTPS backend. |
| Deployment | The backend runs locally. See the README and architecture notes for what a hosted setup needs. |
