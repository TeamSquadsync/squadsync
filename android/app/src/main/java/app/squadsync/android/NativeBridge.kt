package app.squadsync.android

import android.webkit.JavascriptInterface
import org.json.JSONObject

/**
 * The ONLY native actions the web UI can call, exposed to JavaScript as `window.SquadSyncNative`.
 * Nothing here returns model keys, Firebase credentials or anything except this user's own session.
 *
 * Every method first asks the activity whether the page currently shown is our own backend and the
 * app is unlocked; if not, it does nothing. Methods run on a WebView thread, so work that touches
 * the screen is posted to the main thread.
 */
class NativeBridge(private val host: MainActivity) {

    private inline fun ifTrusted(crossinline action: () -> Unit) {
        if (host.bridgeAllowed()) host.runOnUiThread { if (!host.isFinishing) action() }
    }

    /** Session token for API calls. Empty until the user has unlocked. */
    @JavascriptInterface
    fun getToken(): String = if (host.bridgeAllowed()) host.sessionToken() else ""

    /** "light" or "dark": the native theme, so web content always matches the shell. */
    @JavascriptInterface
    fun getTheme(): String = if (AppSettings.isDark(host)) "dark" else "light"

    @JavascriptInterface
    fun setTheme(theme: String) = ifTrusted { if (theme == "light" || theme == "dark") AppSettings.setTheme(host, theme) }

    @JavascriptInterface
    fun openProfile() = ifTrusted { host.openProfile() }

    /** Speech to text. Answers with window.onVoiceResult(text) or window.onVoiceError(message). */
    @JavascriptInterface
    fun startVoice() = ifTrusted { host.startVoice() }

    /** Approval gate. Answers with window.onBiometricResult(ok, "ok" | "cancelled" | "unavailable"). */
    @JavascriptInterface
    fun confirmBiometric(reason: String) = ifTrusted { host.confirmWithBiometrics(reason.take(120)) }

    /** The web UI signed out, or the server rejected the session. */
    @JavascriptInterface
    fun onLogout() = ifTrusted { host.signOut(askServer = false) }

    @JavascriptInterface
    fun requireLogin() = ifTrusted { host.signOut(askServer = false) }

    /** Camera QR scan. Answers with window.onQrResult(text) or window.onQrError(message). */
    @JavascriptInterface
    fun scanQr() = ifTrusted { host.scanQr() }

    /** Offline cache: keep a copy of what the web UI just loaded. kind is one of OfflineCache.KINDS. */
    @JavascriptInterface
    fun saveOffline(kind: String, json: String) {
        if (host.bridgeAllowed()) OfflineCache.save(host.applicationContext, kind, json)
    }

    /** A new inbox item arrived while the app is open: show it as a notification labelled "inbox update". */
    @JavascriptInterface
    fun notifyInbox(title: String, body: String, invitationId: String) {
        if (host.bridgeAllowed()) {
            Notifier.show(host.applicationContext, Notifier.Source.INBOX, title, body, invitationId.toIntOrNull())
        }
    }

    /** Same as notifyInbox, for any kind of inbox item. Tapping it opens `route` (one of our own screens). */
    @JavascriptInterface
    fun notify(title: String, body: String, route: String, key: String) {
        if (host.bridgeAllowed()) {
            Notifier.show(host.applicationContext, Notifier.Source.INBOX, title, body, null,
                route = route, key = key.toIntOrNull())
        }
    }

    /** {"summary": "..."}: one sentence about push on this phone, for the inbox screen. */
    @JavascriptInterface
    fun pushStatus(): String = JSONObject().put("summary", Push.summary(host.applicationContext)).toString()
}
