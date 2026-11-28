# SquadSync: 30-minute presentation outline

Fill in every `[placeholder]` before presenting.

**Team:** `[Team name]`

| Name | Role in the team | Presents |
|---|---|---|
| `[Name 1]` | `[e.g. Backend and matching]` | `[sections]` |
| `[Name 2]` | `[e.g. Android app]` | `[sections]` |
| `[Name 3]` | `[e.g. Web UI]` | `[sections]` |
| `[Name 4]` | `[e.g. AI assistant, demo driver]` | `[sections]` |

## Timing at a glance

| Time | Section | Minutes |
|---|---|---|
| 0:00 | 1. The problem and our answer | 3 |
| 0:03 | 2. Architecture in one picture | 3 |
| 0:06 | 3. Live demo: Android and browser | 13 |
| 0:19 | 4. Trust and control | 3 |
| 0:22 | 5. Performance, scalability, security | 4 |
| 0:26 | 6. What we verified, what we did not | 2 |
| 0:28 | 7. What we would do next, and questions | 2 |

## Before you start (checklist)

- [ ] Backend running with `--host 0.0.0.0`; laptop and phone on the same network (or use the emulator).
- [ ] Demo data reset: `Invoke-RestMethod -Method Post http://localhost:8000/api/demo/reset`
- [ ] Phone: app installed, a fingerprint enrolled, signed **out**, notifications allowed.
- [ ] Browser: one normal window and one private window, both on the sign-in page.
- [ ] Decide who drives the phone and who drives the laptop.
- [ ] Assistant mode badge checked. Say out loud whether it is live or demo mode.
- [ ] On the free Groq tier, leave a few seconds between spoken or typed requests (about three a minute).
      Change the day with the on-screen controls: that step uses no model request.
- [ ] Fallback ready: a screen recording of the walkthrough, in case the network fails.

---

## 1. The problem and our answer (3 min) — `[Name]`

- Hackathon teams form by guesswork: "who knows React?" and then someone cannot make the session.
- A match has two halves: the **skill** and the **hours**. Most tools check only the first.
- SquadSync: students publish skills and availability; a captain says what the team is missing; the
  app proposes people who fit both, explains why, and drafts the invitations.
- The line we hold: the AI helps, **the captain decides**. Nothing is sent without an approval.

## 2. Architecture in one picture (3 min) — `[Name]`

Show the first diagram in `docs/ARCHITECTURE.md`.

- **Three layers.** Native Android shell, shared web UI in a WebView, FastAPI backend with a MySQL database
  (hosted on TiDB Cloud for the deployed app; a SQLite file for local runs).
- **Why hybrid.** Native code does what only a phone can do: biometrics, voice, camera, notifications,
  offline storage. The web layer carries the screens that change fastest, written once for phone and browser.
- **One database.** Android and browser are two views of the same records, kept current by a live channel.
- **Where the AI sits.** Behind the server, with two tools and no ability to send.

## 3. Live demo (13 min) — phone: `[Name]`, laptop: `[Name]`

Follow the 7-step walkthrough in the README. Suggested pacing and what to say:

| Min | Step | Say this |
|---|---|---|
| 1 | **1. Sign in on Android**, open FinPulse | "Native sign-in. The session is encrypted on the phone. Aarav already covers backend; two roles are open." |
| 2 | **2. Ask for Saturday** (type or speak) | "It shows what it understood so we can correct it. Kabir and Meera, each with reasons taken from their profiles, and a kickoff plan inside the session." |
| 2 | **3. Change only the day to Sunday** | "Same request, different day. Kabir drops out because he is free Saturday only. Ananya replaces him. Rohan is free 3 to 5, so he is shown as a partial match, 50%, never as available." |
| 3 | **4. Draft → show empty inbox on web → approve with fingerprint → accept on web** | "Drafting created nothing for Ananya: look at her inbox. Approval needs the captain's fingerprint. Now it appears on her screen without a refresh, and she accepts." |
| 1 | **5. Dashboard on Android** | "Team of two, one role open. Every number is a count of the records under it." |
| 2 | **6. QR on the laptop, scan on the phone as Meera, join** | "The scan only opens a preview. She can pick only roles she qualifies for, and the server rechecks that the role is still free." |
| 1 | **7. Airplane mode, reopen** | "Her team pass, profile and last project are cached and encrypted. It says when it last synced, and anything that needs the server is switched off." |
| 1 | Buffer | If ahead of time: ask for a Solidity developer to show the near-miss view, or show a teammate's star history (tap a name on the roster) and a meeting request. |

If something fails on stage: say what failed, switch to the recording, keep the narration.

## 4. Trust and control (3 min) — `[Name]`

Show the sequence diagram in `docs/ARCHITECTURE.md`.

- **Explainable.** Every recommendation states the facts behind it. The matching rule is shown in the app.
- **Deterministic eligibility.** Code decides who fits. The model interprets the request and writes text.
- **Bounded.** Two tools: find matches, draft invitations. Sending is not a tool.
- **Approval gate.** Authenticated captain, explicit confirmation, biometric on Android. A double tap sends once.
- **Honest labels.** Demo mode is labelled. A local notification is never presented as a remote push.

## 5. Performance, scalability, security (4 min) — `[Name]`

**Performance (measured on the prototype)**

- A change reaches another open client in about half a second over the live channel; polling is the fallback.
- On the laptop, with the demo data (10 students, 4 projects), a match request in demo mode takes about
  13 ms and the feed and dashboard about 10 ms each (median of 30 requests). With a live AI key the
  model's own response time is added on top.
- The web UI is three static files with no build step.
- These numbers describe a small demo database on one machine, not a load test.

**Scalability (what the prototype is, and what would change)**

- Today: one server process, a MySQL database (SQLite for local runs), an in-memory list of live
  connections. Right for one event.
- For many colleges: several API processes, row-level locking in place of one writer at a time, a
  shared pub/sub for live updates, a job queue for push, and matching scoped by campus.
- The assignment search is exhaustive, which is fine for a handful of roles; larger teams need a
  proper matching algorithm.

**Security**

- Passwords are salted and hashed; the server stores only hashes of session tokens.
- Every write checks who is asking. Recipients cannot see drafts.
- The phone keeps the session in the Android Keystore; the WebView can load only our backend, and
  the native bridge exposes thirteen named methods.
- Model keys and the Firebase service account stay on the server. Release builds are HTTPS only.
- Known gaps we would close first: rate limiting, session expiry, email verification.

## 6. What we verified, and what we did not (2 min) — `[Name]`

Show the summary table in `docs/VERIFICATION.md`.

- 124 automated checks pass, including the ten behaviours the brief asked us to test.
- The live assistant was run against Groq, and remote push against Firebase.
- The Android features were exercised on an emulator, including a real remote push through Firebase.
- Testing found three real bugs, which we fixed.
- Not verified: `[update on the day: physical phone? live AI key?]`. State it plainly.

## 7. What we would do next, and questions (2 min) — `[Name]`

- Host the backend over HTTPS and ship a signed build.
- Let a captain knowingly invite a partial match with a proposed shorter session.
- Calendar import for availability; reminders before the session.
- `[Your own idea]`

**Questions.** Likely ones, with short answers:

| Question | Answer |
|---|---|
| What if the AI is wrong? | It cannot change who is eligible; that comes from code. Its interpretation is shown and editable, and nothing is sent without approval. |
| Does it work without an AI key? | Yes. Demo mode uses a deterministic parser and the same matching, drafting and approval. |
| Two people accept the last role at once? | The database fills a role only if it is still empty, so exactly one succeeds. |
| Why not a fully native app? | In 24 hours, one web UI for phone and browser was the faster path; native code is kept for what needs the device. |
| Is student data safe? | See section 5, and be clear about the known gaps. |
