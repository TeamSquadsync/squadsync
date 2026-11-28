package app.squadsync.android

import android.Manifest
import android.app.TimePickerDialog
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Toast
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import app.squadsync.android.databinding.ActivityProfileBinding
import app.squadsync.android.databinding.RowSlotBinding
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/**
 * Native profile management plus the settings that belong to this phone
 * (theme, biometric unlock). It edits the same account record the web profile page edits.
 */
class ProfileActivity : AppCompatActivity() {
    private data class Slot(var day: Int, var start: Int, var end: Int)

    private lateinit var ui: ActivityProfileBinding
    private lateinit var session: SessionStore
    private val slots = mutableListOf<Slot>()
    private var email = ""
    private var loaded = false
    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { showPushState() }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        ui = ActivityProfileBinding.inflate(layoutInflater)
        setContentView(ui.root)
        ui.root.padForSystemBars()
        session = SessionStore(this)

        ui.toolbar.title = getString(R.string.profile_title)
        ui.toolbar.setNavigationIcon(androidx.appcompat.R.drawable.abc_ic_ab_back_material)
        ui.toolbar.setNavigationContentDescription(androidx.appcompat.R.string.abc_action_bar_up_description)
        ui.toolbar.setNavigationOnClickListener { finish() }

        ui.addSlot.setOnClickListener {
            slots.add(Slot(day = 5, start = 14 * 60, end = 18 * 60))
            drawSlots()
        }
        ui.save.setOnClickListener { save() }
        ui.signOut.setOnClickListener { signOut() }
        ui.serverText.text = "Server: ${AppSettings.backendUrl(this)}"

        // Theme: set the switch first, then listen, so only a real tap changes the theme.
        ui.darkSwitch.isChecked = AppSettings.isDark(this)
        ui.darkSwitch.setOnCheckedChangeListener { _, dark -> AppSettings.setTheme(this, if (dark) "dark" else "light") }
        ui.enrollButton.setOnClickListener { openBiometricEnrollment() }
        ui.allowNotifications.setOnClickListener { askForNotifications() }
        ui.testNotification.setOnClickListener {
            val shown = Notifier.showTest(this)
            Toast.makeText(this, if (shown) "Local test notification shown" else "Notifications are turned off for SquadSync",
                Toast.LENGTH_SHORT).show()
        }

        if (savedInstanceState?.getBoolean("loaded") == true) {
            // Recreated (for example after a theme change): keep what the user was editing.
            email = savedInstanceState.getString("email").orEmpty()
            savedInstanceState.getIntArray("slots")?.toList()?.chunked(3)?.forEach { (d, s, e) -> slots.add(Slot(d, s, e)) }
            loaded = true
            ui.emailText.text = email
            drawSlots()
        } else {
            load()
        }
    }

    override fun onResume() {
        super.onResume()
        showBiometricState()     // may have changed if the user just enrolled a fingerprint
        showPushState()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean("loaded", loaded)
        outState.putString("email", email)
        outState.putIntArray("slots", slots.flatMap { listOf(it.day, it.start, it.end) }.toIntArray())
    }

    // ---------- profile ---------------------------------------------------------------------

    private fun load() {
        ui.save.isEnabled = false
        lifecycleScope.launch {
            try {
                val me = Api.call(AppSettings.backendUrl(this@ProfileActivity), "GET", "/api/me", session.token())
                email = me.optString("email")
                // Reputation is earned through approved tasks; it is shown here but cannot be edited.
                me.optJSONObject("reputation")?.let { rep ->
                    val tasks = rep.optInt("tasks")
                    email += if (tasks > 0) "\nReputation: ${rep.optInt("stars")} stars from $tasks approved " +
                        "task${if (tasks == 1) "" else "s"} (average ${rep.optDouble("average")} of 5)"
                    else "\nReputation: no stars yet. Stars come from tasks your captain approves."
                }
                ui.emailText.text = email
                ui.name.setText(me.optString("name"))
                ui.skills.setText(me.optJSONArray("skills").joined())
                ui.roles.setText(me.optJSONArray("preferred_roles").joined())
                ui.experience.setText(me.optString("experience"))
                slots.clear()
                val list = me.optJSONArray("availability") ?: JSONArray()
                for (i in 0 until list.length()) {
                    val item = list.getJSONObject(i)
                    slots.add(Slot(item.getInt("day"), item.getInt("start"), item.getInt("end")))
                }
                drawSlots()
                loaded = true
                ui.save.isEnabled = true
            } catch (e: ApiException) {
                handle(e)
            }
        }
    }

    private fun save() {
        if (ui.name.text.isNullOrBlank()) return showStatus("Enter your name.")
        if (slots.any { it.start >= it.end }) return showStatus("Each time must end after it starts.")
        ui.status.visibility = View.GONE
        ui.save.isEnabled = false
        val body = JSONObject()
            .put("name", ui.name.text.toString().trim())
            .put("skills", ui.skills.text.toString().toJsonList())
            .put("preferred_roles", ui.roles.text.toString().toJsonList())
            .put("experience", ui.experience.text.toString().trim())
            .put("availability", JSONArray(slots.map { JSONObject().put("day", it.day).put("start", it.start).put("end", it.end) }))
        lifecycleScope.launch {
            try {
                Api.call(AppSettings.backendUrl(this@ProfileActivity), "PUT", "/api/me", session.token(), body)
                setResult(RESULT_OK)      // tells MainActivity to refresh the web UI's copy of the profile
                Toast.makeText(this@ProfileActivity, "Profile saved", Toast.LENGTH_SHORT).show()
            } catch (e: ApiException) {
                handle(e)
            } finally {
                ui.save.isEnabled = true
            }
        }
    }

    private fun handle(e: ApiException) {
        if (e.status == 401) signOut() else showStatus(e.message ?: "Something went wrong")
    }

    private fun showStatus(message: String) {
        ui.status.text = message
        ui.status.visibility = View.VISIBLE
    }

    private fun drawSlots() {
        ui.slotContainer.removeAllViews()
        for (slot in slots) {
            val row = RowSlotBinding.inflate(layoutInflater, ui.slotContainer, true)
            // Every row's spinner has the same view id. Without this, Android's automatic state restore
            // (after a theme change or rotation) copies one row's day into all of them. `slots` is the truth.
            row.daySpinner.isSaveEnabled = false
            row.daySpinner.adapter = ArrayAdapter(this, android.R.layout.simple_spinner_dropdown_item, DAYS)
            row.daySpinner.setSelection(slot.day)
            row.daySpinner.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                    slot.day = position
                }

                override fun onNothingSelected(parent: AdapterView<*>?) = Unit
            }
            row.fromButton.text = clock(slot.start)
            row.toButton.text = clock(slot.end)
            row.fromButton.setOnClickListener { pickTime(slot.start) { slot.start = it; drawSlots() } }
            row.toButton.setOnClickListener { pickTime(slot.end) { slot.end = it; drawSlots() } }
            row.removeButton.setOnClickListener { slots.remove(slot); drawSlots() }
        }
    }

    private fun pickTime(current: Int, onPicked: (Int) -> Unit) {
        TimePickerDialog(this, { _, hour, minute -> onPicked(hour * 60 + minute) }, current / 60 % 24, current % 60, false).show()
    }

    // ---------- settings on this phone ----------------------------------------------------------

    private fun showBiometricState() {
        val problem = Biometrics.unlockProblem(this)
        ui.biometricSwitch.setOnCheckedChangeListener(null)
        ui.biometricSwitch.isEnabled = problem == null
        ui.biometricSwitch.isChecked = problem == null && AppSettings.biometricEnabled(this)
        ui.biometricStatus.text = problem ?: "Asked each time you open the app, and again after 2 minutes in the background."
        ui.enrollButton.visibility = if (Biometrics.noneEnrolled(this)) View.VISIBLE else View.GONE
        ui.biometricSwitch.setOnCheckedChangeListener { _, wanted ->
            if (!wanted) {
                AppSettings.setBiometricEnabled(this, false)
            } else {
                // Prove the biometric works before relying on it for unlock.
                Biometrics.prompt(this, "Turn on biometric unlock", "Confirm it is you", Biometrics.FOR_UNLOCK,
                    getString(android.R.string.cancel)) { result ->
                    AppSettings.setBiometricEnabled(this, result == Biometrics.Result.OK)
                    showBiometricState()
                }
            }
        }
    }

    private fun showPushState() {
        ui.pushStatus.text = Push.summary(this)
        ui.allowNotifications.visibility = if (Notifier.allowed(this)) View.GONE else View.VISIBLE
    }

    private fun askForNotifications() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS).not() &&
            !getSharedPreferences("settings", MODE_PRIVATE).getBoolean("asked_notifications_here", false)) {
            getSharedPreferences("settings", MODE_PRIVATE).edit().putBoolean("asked_notifications_here", true).apply()
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            // Already refused once (or an older Android): the switch lives in the system settings.
            startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
        }
    }

    private fun openBiometricEnrollment() {
        val intent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            Intent(Settings.ACTION_BIOMETRIC_ENROLL)
                .putExtra(Settings.EXTRA_BIOMETRIC_AUTHENTICATORS_ALLOWED, Biometrics.FOR_UNLOCK)
        } else {
            Intent(Settings.ACTION_SECURITY_SETTINGS)
        }
        runCatching { startActivity(intent) }.onFailure { runCatching { startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS)) } }
    }

    private fun signOut() {
        val token = session.token()
        val baseUrl = AppSettings.backendUrl(this)
        if (token != null) Push.unregisterDevice(this, baseUrl, token)
        session.signOutLocally()
        if (token != null) lifecycleScope.launch { runCatching { Api.call(baseUrl, "POST", "/api/auth/logout", token) } }
        setResult(RESULT_SIGNED_OUT)
        finish()
    }

    companion object {
        const val RESULT_SIGNED_OUT = RESULT_FIRST_USER + 1
        private val DAYS = listOf("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

        private fun clock(minutes: Int): String {
            val hour = minutes / 60 % 24
            return "%d:%02d %s".format(if (hour % 12 == 0) 12 else hour % 12, minutes % 60, if (hour < 12) "AM" else "PM")
        }

        private fun JSONArray?.joined(): String =
            if (this == null) "" else (0 until length()).joinToString(", ") { optString(it) }

        private fun String.toJsonList(): JSONArray =
            JSONArray(split(",").map { it.trim() }.filter { it.isNotEmpty() })
    }
}
