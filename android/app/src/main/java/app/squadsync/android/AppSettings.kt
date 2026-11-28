package app.squadsync.android

import android.content.Context
import android.content.res.Configuration
import android.net.Uri
import android.view.View
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

/** Non-secret preferences: theme, biometric switch, backend address. */
object AppSettings {
    private fun prefs(context: Context) = context.getSharedPreferences("settings", Context.MODE_PRIVATE)

    // ---- theme: "light", "dark" or null (follow the phone) ----
    fun theme(context: Context): String? = prefs(context).getString("theme", null)

    fun setTheme(context: Context, theme: String) {
        prefs(context).edit().putString("theme", theme).apply()
        applyTheme(context)   // AppCompat recreates open screens with the new colours
    }

    fun applyTheme(context: Context) {
        AppCompatDelegate.setDefaultNightMode(
            when (theme(context)) {
                "dark" -> AppCompatDelegate.MODE_NIGHT_YES
                "light" -> AppCompatDelegate.MODE_NIGHT_NO
                else -> AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM
            }
        )
    }

    fun isDark(context: Context): Boolean =
        (context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES

    // ---- biometric unlock ----
    fun biometricEnabled(context: Context): Boolean = prefs(context).getBoolean("biometric", false)

    fun setBiometricEnabled(context: Context, enabled: Boolean) =
        prefs(context).edit().putBoolean("biometric", enabled).apply()

    // ---- backend address ----
    fun backendOverride(context: Context): String? = prefs(context).getString("backend", null)

    /** Address typed on the sign-in screen, or the one compiled into this build. */
    fun backendUrl(context: Context): String = backendOverride(context) ?: BuildConfig.BACKEND_URL.trimEnd('/')

    /** Saves a new address. Returns an error message, or null when it was accepted. Empty = built-in. */
    fun setBackendOverride(context: Context, raw: String): String? {
        val text = raw.trim().trimEnd('/')
        if (text.isEmpty()) {
            prefs(context).edit().remove("backend").apply()
            return null
        }
        val uri = Uri.parse(text)
        val scheme = uri.scheme?.lowercase()
        if (uri.host.isNullOrEmpty() || scheme !in listOf("http", "https")) {
            return "Enter an address like https://example.com or http://192.168.1.23:8000"
        }
        if (scheme == "http" && !BuildConfig.ALLOW_HTTP) {
            return "This build only allows https:// addresses"
        }
        prefs(context).edit().putString("backend", "$scheme://${uri.encodedAuthority}").apply()
        return null
    }
}

/** Android 15+ draws apps edge to edge; keep content clear of the status bar, nav bar and keyboard. */
fun View.padForSystemBars() {
    ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
        val bars = insets.getInsets(
            WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime()
        )
        view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
        WindowInsetsCompat.CONSUMED
    }
}
