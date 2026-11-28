package app.squadsync.android

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Bitmap
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.speech.RecognizerIntent
import android.view.View
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import app.squadsync.android.databinding.ActivityMainBinding
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.zxing.client.android.Intents
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import java.io.ByteArrayInputStream
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * The native shell. It owns sign-in state, the lock screen, the toolbar and the native features
 * (biometrics, voice, QR camera, notifications, offline cache); the shared web UI (feed, forms,
 * dashboards, assistant) runs inside a locked-down WebView.
 */
class MainActivity : AppCompatActivity() {
    private lateinit var ui: ActivityMainBinding
    private lateinit var session: SessionStore
    private lateinit var baseUrl: String
    private lateinit var baseUri: Uri

    @Volatile private var unlocked = false        // read by the bridge from a WebView thread
    @Volatile private var pageTrusted = false     // true only while our own backend's page is showing
    private var webStarted = false
    private var pageReady = false
    private var loadFailed = false
    private var stoppedAt = 0L
    private var pendingRoute: String? = null      // from a tapped notification, opened once the page is ready
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    private val voiceLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val heard = result.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()
        if (result.resultCode == RESULT_OK && !heard.isNullOrBlank()) {
            // Only fills the text box. The user reads, edits and submits it themselves.
            js("window.onVoiceResult && window.onVoiceResult(${JSONObject.quote(heard)})")
        }
    }

    private val profileLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        when (result.resultCode) {
            RESULT_OK -> js("window.onProfileChanged && window.onProfileChanged()")
            ProfileActivity.RESULT_SIGNED_OUT -> goToLogin(null)
        }
    }

    // The scanner only reads the code. The web UI then shows a preview; joining needs an explicit confirm.
    private val scanLauncher = registerForActivityResult(ScanContract()) { result ->
        val text = result.contents
        when {
            text != null -> js("window.onQrResult && window.onQrResult(${JSONObject.quote(text)})")
            result.originalIntent?.hasExtra(Intents.Scan.MISSING_CAMERA_PERMISSION) == true ->
                js("window.onQrError && window.onQrError('Camera permission is needed to scan. You can type the join code instead.')")
        }
    }

    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        ui = ActivityMainBinding.inflate(layoutInflater)
        setContentView(ui.root)
        ui.root.padForSystemBars()

        session = SessionStore(this)
        baseUrl = AppSettings.backendUrl(this)
        baseUri = Uri.parse(baseUrl)
        if (session.token() == null) {
            goToLogin(null)
            return
        }

        setUpToolbar()
        setUpWebView()
        ui.unlockButton.setOnClickListener { promptUnlock() }
        ui.usePasswordButton.setOnClickListener { signOut(askServer = true) }
        ui.retryButton.setOnClickListener { reload() }
        ui.changeServerButton.setOnClickListener { signOut(askServer = false) }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (unlocked && ui.web.visibility == View.VISIBLE && ui.web.canGoBack()) ui.web.goBack()
                else moveTaskToBack(true)
            }
        })
        rememberDeepLink(intent)

        // Already unlocked if we were recreated (theme change) or the user has just typed their password.
        val alreadyUnlocked = savedInstanceState?.getBoolean(STATE_UNLOCKED)
            ?: intent.getBooleanExtra(EXTRA_FRESH_LOGIN, false)
        if (AppSettings.biometricEnabled(this) && !alreadyUnlocked) {
            lock()
        } else {
            startWeb(savedInstanceState?.getBundle(STATE_WEB))
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        rememberDeepLink(intent)
        openPendingInvitation()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(STATE_UNLOCKED, unlocked)
        if (webStarted) outState.putBundle(STATE_WEB, Bundle().also { ui.web.saveState(it) })
    }

    override fun onStart() {
        super.onStart()
        val away = SystemClock.elapsedRealtime() - stoppedAt
        if (unlocked && stoppedAt > 0 && away > RELOCK_AFTER_MS && AppSettings.biometricEnabled(this)) lock()
        watchNetwork()
    }

    override fun onStop() {
        super.onStop()
        stoppedAt = SystemClock.elapsedRealtime()
        networkCallback?.let { runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(it) } }
        networkCallback = null
    }

    // ---------- toolbar ----------------------------------------------------------------

    private fun setUpToolbar() {
        ui.toolbar.title = getString(R.string.app_name)
        ui.toolbar.inflateMenu(R.menu.main_menu)
        ui.toolbar.setOnMenuItemClickListener { item ->
            when (item.itemId) {
                R.id.menu_profile -> if (unlocked) openProfile()
                R.id.menu_scan -> if (unlocked && pageReady) {
                    js("location.hash = '#/join'")
                    scanQr()
                }
                R.id.menu_theme -> AppSettings.setTheme(this, if (AppSettings.isDark(this)) "light" else "dark")
                R.id.menu_lock ->
                    if (AppSettings.biometricEnabled(this)) lock()
                    else toast("Turn on biometric unlock in Profile & settings first")
                R.id.menu_reload -> if (unlocked) reload()
                R.id.menu_sign_out -> MaterialAlertDialogBuilder(this)
                    .setTitle(R.string.menu_sign_out)
                    .setMessage("Your session and anything cached on this phone will be removed.")
                    .setNegativeButton(android.R.string.cancel, null)
                    .setPositiveButton(R.string.menu_sign_out) { _, _ -> signOut(askServer = true) }
                    .show()
            }
            true
        }
    }

    // ---------- lock / unlock ------------------------------------------------------------

    private fun lock() {
        unlocked = false
        ui.web.visibility = View.INVISIBLE
        ui.errorView.visibility = View.GONE
        ui.lockView.visibility = View.VISIBLE
        val problem = Biometrics.unlockProblem(this)
        // Biometrics were removed from the phone after unlock was switched on: fall back to the password.
        ui.unlockButton.visibility = if (problem == null) View.VISIBLE else View.GONE
        ui.lockDetail.text = problem ?: getString(R.string.locked_body)
        if (problem == null) ui.root.post { promptUnlock() }
    }

    private fun promptUnlock() {
        if (unlocked || isFinishing) return
        Biometrics.prompt(this, "Unlock SquadSync", "Confirm it is you", Biometrics.FOR_UNLOCK,
            getString(android.R.string.cancel)) { result ->
            when (result) {
                Biometrics.Result.OK -> startWeb(null)
                Biometrics.Result.UNAVAILABLE -> lock()       // re-evaluates and shows the password fallback
                Biometrics.Result.CANCELLED -> Unit           // stay locked; the Unlock button tries again
            }
        }
    }

    private fun startWeb(savedWebState: Bundle?) {
        unlocked = true
        ui.lockView.visibility = View.GONE
        if (!webStarted) {
            webStarted = true
            if (savedWebState == null || ui.web.restoreState(savedWebState) == null) ui.web.loadUrl("$baseUrl/")
            Push.registerDevice(this)
            askForNotificationsOnce()
        } else if (!loadFailed) {
            ui.web.visibility = View.VISIBLE
            openPendingInvitation()
        } else {
            showOffline(null)
        }
    }

    private fun askForNotificationsOnce() {
        val prefs = getSharedPreferences("settings", MODE_PRIVATE)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !Notifier.allowed(this)
            && !prefs.getBoolean("asked_notifications", false)) {
            prefs.edit().putBoolean("asked_notifications", true).apply()
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    // ---------- notifications -> the right invitation -------------------------------------

    private fun rememberDeepLink(intent: Intent?) {
        val id = intent?.getIntExtra(Notifier.EXTRA_INVITATION_ID, 0) ?: 0
        val route = Notifier.safeRoute(intent?.getStringExtra(Notifier.EXTRA_ROUTE))
            ?: if (id > 0) "#/invitation/$id" else null
        if (route != null) {
            pendingRoute = route
            intent?.removeExtra(Notifier.EXTRA_ROUTE)
            intent?.removeExtra(Notifier.EXTRA_INVITATION_ID)
        }
    }

    private fun openPendingInvitation() {
        val route = pendingRoute ?: return
        if (!unlocked || !pageReady || !pageTrusted) return      // tried again after unlock / page load
        pendingRoute = null
        // The route was checked against a strict pattern, so it is safe to place in the script.
        js("location.hash = ${JSONObject.quote(route)}")
    }

    // ---------- the locked-down WebView ------------------------------------------------------

    private fun isOurBackend(uri: Uri?): Boolean =
        uri != null && uri.scheme == baseUri.scheme && uri.host == baseUri.host && uri.port == baseUri.port

    @SuppressLint("SetJavaScriptEnabled")
    private fun setUpWebView() {
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        ui.web.settings.apply {
            javaScriptEnabled = true            // our own UI needs it; other origins never load (see below)
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            setSupportMultipleWindows(false)
            javaScriptCanOpenWindowsAutomatically = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setGeolocationEnabled(false)
            cacheMode = WebSettings.LOAD_DEFAULT
        }
        ui.web.addJavascriptInterface(NativeBridge(this), "SquadSyncNative")
        ui.web.webViewClient = object : WebViewClient() {
            // Top-level navigation: stay on our backend. Other https links open in the phone's browser.
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                if (isOurBackend(request.url)) return false
                if (request.url.scheme == "https" && request.hasGesture()) {
                    runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
                }
                return true
            }

            // Every sub-request (scripts, images, frames, fetch): only our backend is ever fetched,
            // so no third-party page or frame can load next to the native bridge.
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                val scheme = request.url.scheme
                // Runs before the page's scripts do, so the bridge already knows whether to trust the page.
                if (request.isForMainFrame) pageTrusted = isOurBackend(request.url)
                if (isOurBackend(request.url) || scheme == "data" || scheme == "blob" || scheme == "about") return null
                return WebResourceResponse("text/plain", "utf-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(ByteArray(0)))
            }

            override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
                pageTrusted = isOurBackend(url?.let(Uri::parse))
                pageReady = false
                loadFailed = false
            }

            override fun onPageFinished(view: WebView, url: String?) {
                pageTrusted = isOurBackend(url?.let(Uri::parse))
                if (!loadFailed && unlocked) {
                    pageReady = true
                    ui.errorView.visibility = View.GONE
                    ui.web.visibility = View.VISIBLE
                    openPendingInvitation()
                }
            }

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (!request.isForMainFrame) return
                loadFailed = true
                pageReady = false
                pageTrusted = false
                if (unlocked) showOffline(error.description?.toString())
            }
        }
    }

    /** The server could not be reached: show what the phone has cached, labelled with when it was saved. */
    private fun showOffline(reason: String?) {
        ui.web.visibility = View.INVISIBLE
        val hasCache = OfflineScreen.fill(this, ui.offlineContainer)
        ui.errorTitle.setText(if (hasCache) R.string.offline_title else R.string.cant_reach_title)
        ui.errorDetail.text = if (hasCache) {
            "Showing what this phone saved. Last synced ${OfflineScreen.formatTime(OfflineCache.lastSync(this))}.\n" +
                "It refreshes by itself when the connection is back."
        } else {
            "$baseUrl\n${reason.orEmpty()}\n\nCheck that the backend is running and that this phone can reach that address."
        }
        ui.errorView.visibility = View.VISIBLE
        ui.errorView.scrollTo(0, 0)
    }

    private fun reload() {
        ui.errorView.visibility = View.GONE
        loadFailed = false
        ui.web.loadUrl("$baseUrl/")
    }

    /** Refresh as soon as the phone is back online; tell the web UI when the connection drops. */
    private fun watchNetwork() {
        if (networkCallback != null) return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = runOnUiThread {
                if (isFinishing || !webStarted) return@runOnUiThread
                ui.web.setNetworkAvailable(true)
                if (loadFailed && unlocked) reload()
            }

            override fun onLost(network: Network) = runOnUiThread {
                if (!isFinishing && webStarted) ui.web.setNetworkAvailable(false)
            }
        }
        runCatching { getSystemService(ConnectivityManager::class.java).registerDefaultNetworkCallback(callback) }
            .onSuccess { networkCallback = callback }
    }

    private fun js(code: String) {
        if (unlocked && pageTrusted) ui.web.evaluateJavascript(code, null)
    }

    // ---------- called by NativeBridge -----------------------------------------------------------

    fun bridgeAllowed(): Boolean = unlocked && pageTrusted

    fun sessionToken(): String = session.token().orEmpty()

    fun openProfile() = profileLauncher.launch(Intent(this, ProfileActivity::class.java))

    fun startVoice() {
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN")
            .putExtra(RecognizerIntent.EXTRA_PROMPT, "Say which teammates you need, and when")
        try {
            voiceLauncher.launch(intent)
        } catch (e: ActivityNotFoundException) {
            js("window.onVoiceError && window.onVoiceError('Speech recognition is not available on this phone. You can type instead.')")
        }
    }

    fun confirmWithBiometrics(reason: String) {
        Biometrics.prompt(this, "Approve and send", reason, Biometrics.FOR_APPROVAL,
            getString(android.R.string.cancel)) { result ->
            js("window.onBiometricResult && window.onBiometricResult(${result == Biometrics.Result.OK}, '${result.name.lowercase()}')")
        }
    }

    /** Opens the camera scanner (it asks for the camera permission itself the first time). */
    fun scanQr() {
        val options = ScanOptions()
            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
            .setPrompt(getString(R.string.scan_prompt))
            .setBeepEnabled(false)
            .setOrientationLocked(false)
        try {
            scanLauncher.launch(options)
        } catch (e: Exception) {
            js("window.onQrError && window.onQrError('The camera could not be opened. You can type the join code instead.')")
        }
    }

    fun signOut(askServer: Boolean) {
        val token = session.token()
        unlocked = false
        if (token != null) Push.unregisterDevice(this, baseUrl, token)
        session.signOutLocally()
        if (askServer && token != null) {
            // Best effort: also end the session on the server. Local sign-out never waits for it.
            lifecycleScope.launch { runCatching { Api.call(baseUrl, "POST", "/api/auth/logout", token) } }
        }
        goToLogin(null)
    }

    private fun goToLogin(message: String?) {
        startActivity(Intent(this, LoginActivity::class.java).putExtra(LoginActivity.EXTRA_MESSAGE, message))
        finish()
    }

    private fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    companion object {
        const val EXTRA_FRESH_LOGIN = "fresh_login"
        private const val STATE_UNLOCKED = "unlocked"
        private const val STATE_WEB = "web"
        private const val RELOCK_AFTER_MS = 2 * 60 * 1000L
    }
}
