# Deploying SquadSync and sharing the app

Two parts: put the backend on the internet, then build an APK that points at it and send that to
your teammates. After this, the app works on any phone on any network, with no laptop involved.

## Part 1: Deploy the backend on Render (free)

The backend and the web UI are one service, so one deployment gives you both.

1. Go to <https://render.com> and sign up with your GitHub account.
2. Click **New → Blueprint**.
3. Choose the repository **TeamSquadsync/squadsync**. (If it is not listed, click *Configure account*
   and give Render access to the TeamSquadsync organisation.)
4. Render reads `render.yaml` and shows one service named `squadsync`. It asks for **GROQ_API_KEY**:
   paste your Groq key. Leave it empty to run the assistant in demo mode.
5. Click **Apply**. The first build takes a few minutes.
6. When it says **Live**, your address is shown at the top, for example
   `https://squadsync.onrender.com`. Open it: you should see the sign-in page with the demo accounts.

**Optional: remote push.** In the service, open **Environment → Secret Files → Add Secret File**.
Name it `firebase.json` and paste the contents of your Firebase service-account file. Save; Render
redeploys. Without this file push is off and the in-app inbox still works.

### What to expect from the free plan

| Behaviour | What it means for you |
|---|---|
| The service sleeps after about 15 minutes with no visitors | The next visit takes up to a minute to wake it. **Open the site a couple of minutes before your demo.** |
| The disk is wiped on every restart or wake-up | The database goes back to the fictional demo data and everyone is signed out. Fine for a demo; not for real accounts. |
| One small server | Plenty for a hackathon demo. |

To keep real accounts between restarts you need a paid plan with a persistent disk (set
`SQUADSYNC_DB` to a path on that disk), or a move to a hosted database.

### Updating the deployment

Push to `main` on GitHub. Render rebuilds and redeploys by itself.

## Part 2: Build the app for the deployed backend

In `android\local.properties` add this line with **your** Render address (no trailing slash):

```properties
squadsync.backendUrl=https://squadsync.onrender.com
```

Then build:

```powershell
cd android
.\gradlew assembleDebug
```

The APK is at `android\app\build\outputs\apk\debug\app-debug.apk`. It now opens the deployed
backend by default; nobody has to type a server address.

This is a debug build, which is fine for a demo and installs on any phone. A Play Store style
release build needs a signing key and is not required here.

## Part 3: Send the app to your teammates

Any of these works. They all deliver the same file.

- **GitHub Release (tidy, one link for everyone).** From the repository root:

  ```powershell
  gh release create v0.3.0 android\app\build\outputs\apk\debug\app-debug.apk --title "SquadSync demo build" --notes "Install on Android 8 or newer. Sign in with a demo account from the README."
  ```

  Teammates open the repository's **Releases** page and download `app-debug.apk`.
- **WhatsApp, Google Drive or email.** Send the APK file directly.

On each phone: open the downloaded file, allow **Install unknown apps** when Android asks, then
install. If an older copy of SquadSync is already installed from a different computer's build,
uninstall it first.

Teammates do not need the repo, a laptop, or any keys to use the app.

## Checklist before the demo

- [ ] Open the Render address a few minutes early so the service is awake.
- [ ] Reset the demo data: open the site, **Reset demo data** on the sign-in page.
- [ ] Confirm the assistant badge says what you expect (Live · Groq, or Demo mode).
- [ ] Keep the laptop setup from the README ready as a fallback if the venue network blocks the site.
