Build “SquadSync,” a working Android app and companion web interface for Microland’s 24-hour hackathon. The selected problem is Team Builder + Skill Match with an agentic AI concierge. Students create profiles, publish skills and availability, browse projects, find teammates for missing roles, and approve invitations.

Implement the project in the current workspace. Inspect existing files first and preserve relevant work. If the folder is empty, initialize it. Make routine engineering decisions yourself. Continue through implementation and verification. I need runnable source code, not just a plan, mockups, or a tutorial.

1. Use the required architecture: native Android shell + WebView

Use this stack unless the existing repository has a compatible implementation:

- Android shell: Kotlin and Android Studio, targeting Android phones.
- Web interface: HTML, CSS, and vanilla JavaScript. Use the same responsive frontend inside the Android WebView and in a desktop browser.
- Backend: Python FastAPI with SQLite for the hackathon. Include a dependency file, database initialization, and repeatable seed data.
- AI: one bounded, tool-calling assistant. Support Gemini through a server-side environment variable. Keep the provider integration small enough to replace.
- Android push notifications: Firebase Cloud Messaging (FCM).

Make the architecture visible in the actual product. Implement profile management, light/dark theme, biometric unlock, voice input, QR scanning, notifications, and offline cache in the Android shell. Render the project feed, forms, search and filters, dashboards, match results, and invitation review in the WebView. The browser version must independently support the core workflows with the same backend and database. A change made on one client must appear on the other.

2. Build the core student workflows

- Account and profile: let a student register, sign in, edit their name, skills, preferred roles, project experience, and available days and time ranges. Provide equivalent profile editing on the web for browser users. Use one shared profile per account.
- Project discovery: show a searchable project feed with skill, role, and availability filters. Each project page shows its goal, captain, existing roster, open roles, and working hours.
- Team creation: let a captain create and edit a project, declare required roles and skills, and set the working window. Derive missing roles from the current roster.
- Captain dashboard: show filled and open roles, team size, and pending invitations. Make each count lead to the records behind it.
- Invitations: a captain can review and edit a draft before sending. The recipient can accept or decline. Acceptance updates membership, the open role, and the dashboard. A pending invitation must leave the role open.
- QR joining: let a captain display a team QR code on the web or phone. Scanning it on Android opens a preview with the team name and open roles. A signed-in student chooses an eligible role and explicitly confirms before joining. Recheck capacity on the server.
- Solo-student discovery: recommend projects where the student can fill an open role and attend the working session. Reuse the teammate matching logic.

3. Make matching explainable and testable

Use backend code to calculate eligibility. Use the AI to interpret a goal, call app tools, explain their results, and draft invitations.

Define a simple matching rule and show it in the UI. For the demo, treat the project’s working window as required attendance. A student available from 3–5 PM for a 2–6 PM session is a partial match. Show partial matches separately with the exact overlap. Never silently present them as fully available. Store times consistently and display the demo in India Standard Time.

Match against the roles the team still needs. Exclude the captain and existing members, avoid assigning one student to two open slots, and handle a student who qualifies for multiple roles. Prefer a combination that fills more distinct roles. Use profile evidence and shared hours for tie-breaking. If a role has no eligible student, show the gap and let the captain adjust the time or requirements.

Every recommendation should explain “why this person?” with actual profile facts, such as “Lists React, built a dashboard, and is available Sunday 2–6 PM.” Explanations, headcounts, and dashboard figures must come from stored records.

4. Implement one bounded AI workflow

Example spoken or typed goal:
“I already handle Python and backend. Find a React developer and someone to pitch for my fintech demo on Sunday from 2 to 6 PM.”

Give the assistant two app tools:
- find_team_matches: reads the project, roster, profiles, and availability, then returns candidate IDs, role coverage, and evidence.
- draft_invitations: prepares editable introductions for selected eligible candidates using the project and match evidence.

The assistant should display its interpretation of roles and hours so the user can correct it. If a required detail is missing from both the request and project context, ask one focused question. Show the proposed role split, why each student fits, and the next step. If the user changes Saturday to Sunday, rerun matching against the new time.

Keep sending outside the AI toolset. Drafting must create no outgoing message or notification. Only a separate, authenticated user approval action may send. Repeated taps or request retries must not send duplicate invitations.

Implement real provider tool calling when a Gemini key is configured. Also provide a clearly labeled, key-free demo mode that exercises the same matching, drafting, approval, and database paths using deterministic logic. Display which mode is active. If the live provider fails, show the error and offer demo mode explicitly.

5. Implement the Android capabilities end to end

- Biometrics: after an initial account sign-in, offer biometric unlock for the returning user. Use Android’s biometric prompt and secure session storage. Handle devices without enrolled biometrics.
- Theme: persist light/dark preference and apply it consistently to native screens and web content.
- Voice: put a microphone button beside the assistant input. Use Android speech recognition, show the transcript, and allow editing before submission. Keep typing available if speech recognition or permission is unavailable.
- Offline cache: after an online visit, retain the user’s profile and last-loaded project or dashboard on the device. Show cached content after an offline app restart, label it with the last sync time, and refresh on reconnect. Keep actions that require server confirmation disabled while offline. Clear private cached data on logout.
- Push: implement FCM device registration and backend delivery for approved invitations. Tapping a notification should open the correct invitation. Include Android notification permission handling and an in-app inbox. The inbox must work without Firebase credentials. Clearly distinguish an inbox update or local test notification from a verified remote push.
- QR: generate a scannable team code and implement actual camera scanning on Android. Provide a join code or link as a fallback. Handle invalid codes and roles filled after the preview opened.
- WebView: limit navigation and native bridge access to trusted app content. Expose only the specific native actions the web UI needs. Keep model keys, Firebase admin credentials, and session secrets out of JavaScript and the repository.

6. Seed a demo that proves the app responds to changes

Provide fictional student accounts, documented demo credentials, one fintech project, and enough other projects to make filters useful. Include:
- A captain who already covers Python/backend.
- A React developer available Saturday 2–6 PM only.
- A different React developer available Sunday 2–6 PM only.
- A pitch candidate available for both sessions.
- A partial match available Sunday 3–5 PM.
- A skill with no matching student.

Make this exact walkthrough possible:
1. Sign in as captain on Android and open the fintech project.
2. Ask for a frontend developer and pitch teammate for Saturday. Review the matches and their reasons.
3. Change only the day to Sunday. The React recommendation should change, the pitch candidate should stay, and the partial match should show two hours of overlap.
4. Draft an invitation. Show that the recipient’s inbox is still empty. Approve it once, then sign in as the recipient on the web and accept it.
5. Refresh the Android dashboard and show the updated roster and remaining open role.
6. Display the team QR on the web. Join the remaining role from a separate eligible Android account and show the roster update.
7. Disconnect the phone and reopen a previously viewed project to demonstrate offline cache.

Include a repeatable way to reset fictional demo data without affecting a non-demo database.

7. Deliver the hackathon submission materials

- Complete Android, frontend, and backend source, organized for a public GitHub repository. Include .gitignore, .env.example, and placeholders or setup instructions for external credentials. Do not publish anything or commit secrets.
- A README with exact setup and run commands for Windows PowerShell, Android Studio, and VS Code. Explain emulator networking and physical-phone networking separately. Make the backend URL configurable and keep development-only HTTP settings out of release builds.
- A debug APK if the available environment can build one. State its exact path. Otherwise provide the exact Gradle command and identify the missing build dependency.
- Mermaid diagrams for application architecture, database relationships, and the AI match → draft → approve → accept sequence.
- A short 30-minute presentation outline with placeholders for team names and roles, a live Android and browser walkthrough, and a concise explanation of performance, scalability, and security. Describe the actual prototype and identify what would need to change for a larger deployment.
- A small verification table showing what passed, what failed, and what requires a phone, credentials, or another environment.

8. Verify before finishing

Run the backend and exercise the real API and database. Test the Saturday/Sunday candidate switch, partial overlap, missing skills, drafts causing no send, duplicate approval, unauthorized sending, acceptance updating the roster, and two students trying to fill the final role. Verify the browser workflow and compile the Android app wherever the available tools permit. Distinguish code that compiles from features actually verified on an emulator or physical phone.

Prioritize the working path from profile → match → explain → draft → approve → accept → updated roster. Build this first, then complete the native capabilities and remaining flows. Keep the design readable on a phone and the code understandable to a college hackathon team.

At the end, give me the project locations, exact commands to launch it, demo accounts, the shortest successful walkthrough, checks actually run, and any configuration I still need to supply.