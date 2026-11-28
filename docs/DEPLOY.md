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

### Keep data between restarts: connect a MySQL database

Render's free disk is wiped on every restart, so accounts disappear. Pointing the service at a
MySQL database fixes that.

**The team's deployment already does this.** `https://squadsync-p4n4.onrender.com` uses a free TiDB
Cloud Starter cluster (MySQL-compatible, Singapore region); its `/api/health` reports
`"database":"mysql"`. The steps below are for setting it up again or for another copy of the app.

1. Create a hosted MySQL 8 database with any provider that offers one (the team's is a free TiDB
   Cloud Starter cluster, which is MySQL-compatible; pick the region nearest the Render service), and copy its connection
   details. Make sure it accepts connections from the internet.
2. In Render, open the **squadsync** service → **Environment** → **Add Environment Variable**:
   - Key: `DATABASE_URL`
   - Value: `mysql://USER:PASSWORD@HOST:PORT/DATABASE?ssl=true`
3. If the provider gives you a CA certificate file (`ca.pem`): add it under **Secret Files** with the
   name `ca.pem`, and end the URL with `?ssl_ca=/etc/secrets/ca.pem` in place of `?ssl=true`.
4. Save. Render restarts the service, which creates the tables and the demo data.
5. Open `https://YOUR-ADDRESS.onrender.com/api/health`. It should say `"database":"mysql"`.
   - Still `"sqlite"` with no other message: the variable is not reaching the service. It was not
     saved (use **Save, rebuild, and deploy**), or it was added to an environment group or another
     service.
   - A `"database_note"` line: the value or the key name is wrong, and the note says which.

Things to know once it is connected:

- **Speed.** Every query travels from Render to the database. With the two in different regions
  (the team's are), a screen takes about 1 to 2.5 seconds on the deployed app, where SQLite took
  about half a second. Create the database in the region nearest the Render service to avoid this.
- **One database, every copy of the app.** A laptop whose `.env` has the same `DATABASE_URL` reads
  and writes the same data as the live site, and "Reset demo data" on either affects both. Use a
  different database name in the URL (or leave `DATABASE_URL` empty) for local work.
- **Tests.** `SQUADSYNC_TEST_DATABASE_URL` drops every table before each test. Never point it at
  the database the live site uses.

If a password contains characters such as `@`, `:` or `/`, they must be percent-encoded in the URL
(`@` becomes `%40`). Never paste the URL into chat or commit it: it contains the password.

After this, "Reset demo data" still restores the fictional accounts, and everything people create
stays until you delete it.

### What to expect from the free plan

| Behaviour | What it means for you |
|---|---|
| The service sleeps after about 15 minutes with no visitors | The next visit takes up to a minute to wake it. **Open the site a couple of minutes before your demo.** |
| The disk is wiped on every restart or wake-up | **Without `DATABASE_URL`:** the database goes back to the fictional demo data and everyone is signed out. **With MySQL connected:** nothing is lost. |
| One small server | Plenty for a hackathon demo. |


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
