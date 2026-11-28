# SquadSync architecture

Three layers, one database. The diagrams below render on GitHub.

- [Application architecture](#application-architecture)
- [Database relationships](#database-relationships)
- [Sequence: match → draft → approve → accept](#sequence-match--draft--approve--accept)
- [Design rules](#design-rules)
- [Security](#security)
- [What would change for a larger deployment](#what-would-change-for-a-larger-deployment)

## Application architecture

```mermaid
flowchart LR
    subgraph CLIENTS["Clients"]
        direction TB
        subgraph PHONE["Android app (Kotlin)"]
            direction TB
            NATIVE["Native shell<br/>sign-in, biometric unlock, toolbar,<br/>profile and settings, offline screen"]
            HW["Native capabilities<br/>BiometricPrompt, speech recognition,<br/>QR camera, notifications, Keystore"]
            BRIDGE["NativeBridge<br/>13 allowed methods, own origin only"]
            WEBVIEW["WebView<br/>loads the web UI from the backend"]
            NATIVE --- HW
            NATIVE --- BRIDGE
            BRIDGE --- WEBVIEW
        end
        subgraph BROWSER["Desktop browser"]
            WEBUI["Web UI<br/>HTML, CSS, vanilla JavaScript"]
        end
    end

    subgraph SERVER["Backend (Python, FastAPI)"]
        direction TB
        API["REST API + live sync WebSocket<br/>auth, profiles, projects, invitations, inbox"]
        ASSIST["assistant.py<br/>2 tools: find_team_matches, draft_invitations"]
        MATCH["matching.py<br/>deterministic rules"]
        APPROVE["Approval gate<br/>captain only, idempotent"]
        PUSHMOD["push.py"]
        DB[("MySQL<br/>(SQLite for local runs)")]
        API --> ASSIST
        API --> APPROVE
        ASSIST --> MATCH
        MATCH --> DB
        APPROVE --> DB
        APPROVE --> PUSHMOD
    end

    subgraph EXTERNAL["Optional services"]
        direction TB
        LLM["Groq or Gemini"]
        FCM["Firebase Cloud Messaging"]
    end

    WEBVIEW <-- "HTTPS (HTTP in debug)<br/>+ change notices" --> API
    WEBUI <-- "HTTPS<br/>+ change notices" --> API
    NATIVE -- "sign-in, profile" --> API
    ASSIST -- "goal text, tool results" --> LLM
    PUSHMOD -- "approved invitation" --> FCM
    FCM -. "push" .-> HW
```

The same web UI files are served to the WebView and to the browser. Inside the app, the web UI
detects the bridge and hands sign-in, profile, theme, voice, QR and biometric approval to native code.

## Database relationships

```mermaid
erDiagram
    USERS ||--o{ AVAILABILITY : "is free at"
    USERS ||--o{ SESSIONS : "signed in as"
    USERS ||--o{ PROJECTS : captains
    USERS ||--o{ DEVICES : "registers for push"
    USERS ||--o{ NOTIFICATIONS : "has in inbox"
    USERS ||--o{ ASSISTANT_RUNS : asks
    PROJECTS ||--|{ PROJECT_ROLES : "has role slots"
    USERS |o--o{ PROJECT_ROLES : fills
    PROJECTS ||--o{ INVITATIONS : "recruits with"
    PROJECT_ROLES ||--o{ INVITATIONS : "is offered in"
    USERS ||--o{ INVITATIONS : "sends or receives"
    PROJECTS ||--o{ JOIN_REQUESTS : "is asked through"
    PROJECT_ROLES ||--o{ JOIN_REQUESTS : "is asked for in"
    USERS ||--o{ JOIN_REQUESTS : "asks with"
    INVITATIONS ||--o{ NOTIFICATIONS : triggers
    PROJECTS ||--o{ ASSISTANT_RUNS : "is about"
    PROJECTS ||--o{ TASKS : "has work"
    USERS ||--o{ TASKS : "is assigned"
    PROJECTS ||--o{ MEETINGS : schedules
    USERS ||--o{ MEETINGS : requests
    TASKS |o--o{ MEETINGS : "is reviewed in"
    MEETINGS ||--o{ NOTIFICATIONS : "announces and reminds"

    USERS {
        int id PK
        string email UK
        string password_hash
        string name
        json skills
        json preferred_roles
        string experience
        bool is_demo
    }
    AVAILABILITY {
        int id PK
        int user_id FK
        int day "0 Monday to 6 Sunday"
        int start_min "minutes since midnight IST"
        int end_min
    }
    SESSIONS {
        string token_hash PK
        int user_id FK
    }
    PROJECTS {
        int id PK
        string name
        string goal
        int captain_id FK
        string join_code UK
        int work_day
        int work_start
        int work_end
        bool is_demo
    }
    PROJECT_ROLES {
        int id PK
        int project_id FK
        string name
        json required_skills
        int filled_by FK "null means open role"
        string filled_via "captain, invitation, join_code or request"
    }
    INVITATIONS {
        int id PK
        int project_id FK
        int role_id FK
        int from_user FK
        int to_user FK
        string message
        string status "draft, sent, accepted, declined, cancelled, expired"
        json evidence "the match facts shown to the captain"
        string idempotency_key
    }
    JOIN_REQUESTS {
        int id PK
        int project_id FK
        int role_id FK
        int user_id FK
        string message
        string status "pending, approved, rejected, withdrawn, expired"
        string decision_note "the captain's note on a rejection"
    }
    NOTIFICATIONS {
        int id PK
        int user_id FK
        int invitation_id FK
        string kind
        string channel "inbox, or push once FCM accepted it"
        bool is_read
    }
    DEVICES {
        int id PK
        int user_id FK
        string token UK "FCM registration token"
    }
    TASKS {
        int id PK
        int project_id FK
        int assignee_id FK
        string title
        string status "open, submitted, approved"
        int stars "1 to 5, set by the captain on approval"
        int approved_by FK
    }
    MEETINGS {
        int id PK
        int project_id FK
        int requested_by FK
        int task_id FK "optional"
        string topic
        string purpose "update, discussion, task_review"
        string starts_at "UTC timestamp"
        string meet_link
        string status "requested, scheduled, declined, cancelled"
        string reminded_at "set once the reminder is sent"
    }
    ASSISTANT_RUNS {
        int id PK
        string conversation_id
        int user_id FK
        int project_id FK
        json interpretation
        json result
    }
```

Three constraints carry the important guarantees:

| Constraint | Guarantee |
|---|---|
| Unique `(project_id, filled_by)` on filled role slots | A student holds at most one role per team. |
| Unique `(role_id, to_user)` on live invitations | No duplicate draft or sent invitation for the same person and role. |
| Unique `(user_id, kind, invitation_id)` on notifications | The same event can never land in an inbox twice. |
| Unique `(user_id, kind, meeting_id)` on notifications | Each meeting notice, including the reminder, arrives once per person. |

Reputation has no table of its own. Stars live on approved rows in `TASKS`; totals, averages and the
contribution history are counted from those rows whenever they are shown.

The roster is not a separate table: it is the role slots that have `filled_by` set. Open roles,
team size and dashboard counts are all derived from those rows.

## Sequence: match → draft → approve → accept

```mermaid
sequenceDiagram
    autonumber
    actor Captain
    participant App as Android app / web UI
    participant API as Backend API
    participant AI as Assistant (demo parser or LLM)
    participant M as matching.py
    participant DB as SQLite
    actor Student as Recipient

    Captain->>App: Types or speaks a goal
    App->>API: POST /api/assistant/message
    API->>AI: Goal + project context
    AI->>M: Tool call: find_team_matches(roles, day, hours)
    M->>DB: Read roster, profiles, availability
    M-->>AI: Candidates, evidence, partial overlaps, gaps
    AI-->>API: Explanation text
    API-->>App: Interpretation + proposal or near-miss view
    Note over Captain,App: Captain can correct roles, day or hours and rerun

    Captain->>App: Ticks candidates, taps Draft invitations
    App->>API: POST /api/assistant/draft
    API->>M: Recheck each candidate is a full match
    API->>DB: Insert invitation with status = draft
    API-->>App: Drafts created, sent: 0
    Note over DB,Student: Nothing exists for the recipient yet.<br/>No inbox item, no notification.

    Captain->>App: Edits the draft, taps Approve & send
    App->>Captain: Biometric prompt (Android) or confirm step (web)
    Captain-->>App: Confirms
    App->>API: POST /api/invitations/{id}/approve + Idempotency-Key
    API->>DB: Check caller is the captain
    API->>DB: UPDATE status = sent WHERE status = draft
    alt first approval
        API->>DB: Insert inbox notification
        API-->>App: newly_sent = true
        API--)Student: Live update, and push if Firebase is configured
    else repeated tap or retry
        API-->>App: already_sent = true, nothing more is sent
    end

    Student->>App: Opens invitation, taps Accept and join
    App->>API: POST /api/invitations/{id}/accept
    API->>DB: BEGIN IMMEDIATE
    API->>DB: UPDATE role SET filled_by WHERE filled_by IS NULL
    alt role still open
        API->>DB: status = accepted, notify captain
        API-->>App: Joined
        API--)Captain: Dashboard updates live
    else role was just filled
        API->>DB: status = expired
        API-->>App: 409 That role was just filled
    end
```

## One codebase, two databases

The app runs on **MySQL** when `DATABASE_URL` is set, and on a **SQLite** file otherwise (local runs
and the test suite, where nothing has to be installed). Queries are written once. `db_mysql.py`
gives MySQL the same small interface the code already used and handles the differences:

| SQLite | MySQL | Why |
|---|---|---|
| `?` placeholders, `INSERT OR IGNORE` | `%s`, `INSERT IGNORE` | Translated automatically for every statement. |
| "Unique only where…" indexes | A unique key that includes a nullable column | MySQL has no partial indexes, but lets NULLs repeat. For invitations a generated column `live` is 1 for draft/sent and NULL otherwise. |
| `BEGIN IMMEDIATE` (one writer at a time) | A named lock (`GET_LOCK`) around each write transaction | Keeps the "is the role still free?" checks exactly as safe as before. |
| `COLLATE NOCASE` on email and join code | An explicit case-insensitive collation (`utf8mb4_general_ci`) on those two columns | Same behaviour. Stated explicitly because MySQL-compatible servers differ in their default: TiDB compares case-sensitively. |
| A new connection per request | A small pool of reused connections | Connecting to a remote database is slow. |

Both run the same backend tests and the same live and browser suites.

## Design rules

- **Eligibility is computed by `matching.py` only.** The AI interprets a goal, calls tools, explains
  their results and drafts messages. It never decides who is eligible and never produces headcounts.
- **Sending is not an AI tool.** The assistant has exactly two tools. Only
  `POST /api/invitations/{id}/approve`, called by the signed-in captain, sends.
- **Approve is idempotent.** The state change is a conditional update, so a double tap, a retry or
  three simultaneous requests produce one sent invitation and one notification.
- **Filling a role is a conditional update inside a single-writer transaction** (`BEGIN IMMEDIATE` on
  SQLite, a named lock on MySQL). Two students racing for the
  last role get exactly one success and one `409`.
- **Stars are awarded once, by the captain, for finished work.** Approval is a conditional update from
  `submitted` to `approved`; a repeat changes nothing, and a captain's own task earns no stars.
  Reputation is shown as evidence beside a match and never changes eligibility or ranking.
- **A join request never bypasses the rules.** Only a student who lists every required skill can
  ask (the same `matching.py` check as everywhere else); the captain sees their profile and how
  their hours fit, and decides. Approval fills the role through the same single code path as an
  accepted invitation or a join code, so it is equally race-safe, and every decision notifies the
  candidate in the same transaction.
- **Ending a membership is a conditional update too.** A member leaving, or the captain removing
  them, empties the slot only if that person still holds it, and writes the notice to the other side
  in the same transaction. Leave racing remove changes the roster once and sends one notice. Removal
  by the captain also changes the join code; nothing is deleted, so earned stars stay.
- **A meeting reminder is claimed before it is sent.** `reminded_at` is set with a conditional update,
  so the background loop and an inbox load can both check without sending twice.
- **Live sync carries no data.** The WebSocket only says "something changed"; clients re-fetch
  through the authorised API. A lost message cannot make a screen wrong, and polling covers a dropped socket.
- **Times** are stored as day of week plus minutes since midnight, India Standard Time, and
  formatted in one place.
- **Demo rows are flagged `is_demo`.** The reset deletes and re-creates only those rows.

## Security

| Area | What the prototype does |
|---|---|
| Passwords | PBKDF2-SHA256 with a per-user salt. |
| Sessions | Random bearer tokens; only a SHA-256 hash is stored on the server. |
| Authorisation | Every write checks the caller: captain for drafts, approval and dashboard; recipient for accept and decline. Recipients cannot see drafts at all. |
| Session on the phone | Encrypted with an AES key held in the Android Keystore. Not included in backups. |
| WebView | Navigation and every sub-request are limited to the backend's origin. No file or content access. Other links open in the phone's browser. |
| Native bridge | Thirteen named methods. Each one checks that the page is the backend's own and that the app is unlocked. |
| Secrets | Model keys and the Firebase service account are read on the server from `.env`. They are never sent to JavaScript and never committed. |
| Transport | Release builds are HTTPS only. Plain HTTP is allowed in debug builds for local development. |
| Offline cache | Encrypted with the Keystore key, deleted on sign-out. |

Known limits of the prototype: no rate limiting or account lockout, no email verification, session
tokens do not expire, and the WebSocket notice goes to every connected client (it contains no data).

## What would change for a larger deployment

| Today | For many colleges or thousands of users |
|---|---|
| MySQL with one writer at a time (a named lock), one server process | Row-level locks on the project being changed; several API processes behind a load balancer |
| In-process WebSocket list | A shared pub/sub (for example Redis) so every process can notify every client, with per-team channels |
| Matching reads all profiles per request | Index students by skill and day; match within a campus or event |
| Exhaustive assignment search (fine for a handful of roles) | A bipartite matching algorithm |
| Push sent from a request background task | A job queue with retries |
| Demo sessions that never expire | Expiring and refreshable sessions, rate limits, email verification |
| Debug APK, HTTP on a LAN | Signed release build, HTTPS backend, certificate from a public authority |
