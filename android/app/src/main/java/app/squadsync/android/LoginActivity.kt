package app.squadsync.android

import android.content.Intent
import android.os.Bundle
import android.view.View
import androidx.activity.enableEdgeToEdge
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import app.squadsync.android.databinding.ActivityLoginBinding
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlinx.coroutines.launch
import org.json.JSONObject

/** Native sign-in. The password is typed here, never inside the WebView. */
class LoginActivity : AppCompatActivity() {
    private lateinit var ui: ActivityLoginBinding
    private var registering = false

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        ui = ActivityLoginBinding.inflate(layoutInflater)
        setContentView(ui.root)
        ui.root.padForSystemBars()

        registering = savedInstanceState?.getBoolean("registering") ?: false
        showMode()
        if (savedInstanceState == null) ui.server.setText(AppSettings.backendOverride(this).orEmpty())
        ui.serverHelp.text = getString(
            if (BuildConfig.ALLOW_HTTP) R.string.server_help_debug else R.string.server_help_release
        ) + "\nBuilt-in address: ${BuildConfig.BACKEND_URL}"
        intent.getStringExtra(EXTRA_MESSAGE)?.let(::showError)

        ui.toggleMode.setOnClickListener {
            registering = !registering
            showMode()
        }
        ui.useDemo.setOnClickListener {
            ui.email.setText("aarav@squadsync.demo")
            ui.password.setText("demo1234")
        }
        ui.submit.setOnClickListener { submit() }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean("registering", registering)
    }

    private fun showMode() {
        ui.nameLayout.visibility = if (registering) View.VISIBLE else View.GONE
        ui.submit.setText(if (registering) R.string.create_account else R.string.sign_in)
        ui.toggleMode.setText(if (registering) R.string.switch_to_sign_in else R.string.switch_to_register)
    }

    private fun showError(message: String) {
        ui.error.text = message
        ui.error.visibility = View.VISIBLE
    }

    private fun submit() {
        val email = ui.email.text?.toString()?.trim().orEmpty()
        val password = ui.password.text?.toString().orEmpty()
        val name = ui.name.text?.toString()?.trim().orEmpty()
        if (email.isEmpty() || password.length < 6 || (registering && name.isEmpty())) {
            showError("Enter your email, a password of at least 6 characters" + if (registering) " and your name." else ".")
            return
        }
        AppSettings.setBackendOverride(this, ui.server.text?.toString().orEmpty())?.let {
            showError(it)
            return
        }
        ui.error.visibility = View.GONE
        ui.submit.isEnabled = false
        lifecycleScope.launch {
            try {
                val body = JSONObject().put("email", email).put("password", password)
                if (registering) body.put("name", name)
                val path = if (registering) "/api/auth/register" else "/api/auth/login"
                val answer = Api.call(AppSettings.backendUrl(this@LoginActivity), "POST", path, body = body)
                SessionStore(this@LoginActivity).save(answer.getString("token"))
                offerBiometricUnlock()
            } catch (e: ApiException) {
                showError(e.message ?: "Sign-in failed")
                ui.submit.isEnabled = true
            }
        }
    }

    /** After the first password sign-in, offer biometric unlock for next time (if the phone can do it). */
    private fun offerBiometricUnlock() {
        if (!Biometrics.canUnlock(this)) {
            AppSettings.setBiometricEnabled(this, false)
            openApp()
            return
        }
        MaterialAlertDialogBuilder(this)
            .setTitle("Unlock with fingerprint or face?")
            .setMessage("Next time you open SquadSync you can unlock it with your fingerprint or face instead of typing your password. You can change this in Profile & settings.")
            .setCancelable(false)
            .setNegativeButton("Not now") { _, _ ->
                AppSettings.setBiometricEnabled(this, false)
                openApp()
            }
            .setPositiveButton("Turn on") { _, _ ->
                AppSettings.setBiometricEnabled(this, true)
                openApp()
            }
            .show()
    }

    private fun openApp() {
        startActivity(
            Intent(this, MainActivity::class.java)
                .putExtra(MainActivity.EXTRA_FRESH_LOGIN, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        )
        finish()
    }

    companion object {
        const val EXTRA_MESSAGE = "message"
    }
}
