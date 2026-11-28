package app.squadsync.android

import android.content.Context
import android.graphics.Typeface
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import com.google.zxing.BarcodeFormat
import com.journeyapps.barcodescanner.BarcodeEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import org.json.JSONArray
import org.json.JSONObject

/** Draws the cached data natively when the server cannot be reached. Read-only by design. */
object OfflineScreen {

    fun formatTime(millis: Long): String =
        SimpleDateFormat("d MMM, h:mm a", Locale.ENGLISH).apply { timeZone = TimeZone.getTimeZone("Asia/Kolkata") }
            .format(Date(millis)) + " IST"

    /** Fills [container] with cards. Returns false when there is nothing cached to show. */
    fun fill(context: Context, container: LinearLayout): Boolean {
        container.removeAllViews()
        if (OfflineCache.lastSync(context) == 0L) return false

        json(context, "pass")?.let { text ->
            val teams = runCatching { JSONArray(text) }.getOrNull() ?: return@let
            for (i in 0 until teams.length()) passCard(context, container, teams.getJSONObject(i), "pass")
        }
        obj(context, "profile")?.let { me ->
            card(context, container, "Your profile", "profile").apply {
                line(this, me.optString("name"), bold = true)
                line(this, "Skills: " + me.optJSONArray("skills").joined().ifEmpty { "none listed" })
                line(this, "Preferred roles: " + me.optJSONArray("preferred_roles").joined().ifEmpty { "none listed" })
                val slots = me.optJSONArray("availability")
                val labels = (0 until (slots?.length() ?: 0)).map { slots!!.getJSONObject(it).optString("label") }
                line(this, "Available: " + labels.joinToString(", ").ifEmpty { "no times listed" })
            }
        }
        obj(context, "dashboard")?.let { d ->
            val counts = d.optJSONObject("counts") ?: JSONObject()
            val project = d.optJSONObject("project") ?: JSONObject()
            card(context, container, "Last dashboard: ${project.optString("name")}", "dashboard").apply {
                line(this, "Team size ${counts.optInt("team_size")} · filled roles ${counts.optInt("filled_roles")} · " +
                    "open roles ${counts.optInt("open_roles")} · pending invitations ${counts.optInt("pending_invitations")}")
                roster(this, d.optJSONArray("roster"))
            }
        }
        obj(context, "project")?.let { p ->
            card(context, container, "Last project viewed: ${p.optString("name")}", "project").apply {
                line(this, p.optString("goal"))
                line(this, "Captain ${p.optString("captain_name")} · ${p.optJSONObject("window")?.optString("label")} IST")
                roster(this, p.optJSONArray("roster"))
                val open = p.optJSONArray("open_roles")
                val names = (0 until (open?.length() ?: 0)).map { open!!.getJSONObject(it).optString("name") }
                line(this, "Open roles: " + names.joinToString(", ").ifEmpty { "none" })
            }
        }

        // Anything that needs the server to confirm stays switched off until we are back online.
        card(context, container, "Needs a connection", null).apply {
            line(this, "These are paused while you are offline. Nothing is sent or changed until the server confirms it.")
            for (label in listOf("Find teammates", "Approve & send invitations", "Accept or decline", "Join a team")) {
                addView(Button(context).apply { text = label; isEnabled = false })
            }
        }
        return true
    }

    private fun passCard(context: Context, container: LinearLayout, team: JSONObject, kind: String) {
        card(context, container, "Team pass: ${team.optString("name")}", kind).apply {
            line(this, "Your role: ${team.optString("my_role").ifEmpty { "member" }}", bold = true)
            line(this, "Session: ${team.optString("window")} IST · Captain ${team.optString("captain")}")
            roster(this, team.optJSONArray("roster"))
            val code = team.optString("join_code")
            if (code.isNotEmpty() && code != "null") {
                line(this, "Join code: $code", bold = true)
                runCatching {
                    val size = (220 * context.resources.displayMetrics.density).toInt()
                    val bitmap = BarcodeEncoder().encodeBitmap("squadsync://join/$code", BarcodeFormat.QR_CODE, size, size)
                    addView(ImageView(context).apply {
                        setImageBitmap(bitmap)
                        contentDescription = "QR code for join code $code"
                    }, LinearLayout.LayoutParams(size, size).apply { gravity = Gravity.CENTER_HORIZONTAL })
                }
                line(this, "Teammates can scan this now, but they need a connection to finish joining.")
            }
        }
    }

    // ---------- small view helpers ---------------------------------------------------------

    private fun json(context: Context, kind: String): String? = OfflineCache.load(context, kind)

    private fun obj(context: Context, kind: String): JSONObject? =
        json(context, kind)?.let { runCatching { JSONObject(it) }.getOrNull() }

    private fun JSONArray?.joined(): String =
        if (this == null) "" else (0 until length()).joinToString(", ") { optString(it) }

    private fun dp(context: Context, value: Int) = (value * context.resources.displayMetrics.density).toInt()

    private fun card(context: Context, container: LinearLayout, title: String, kind: String?): LinearLayout {
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = ContextCompat.getDrawable(context, R.drawable.bg_card)
            setPadding(dp(context, 16), dp(context, 14), dp(context, 16), dp(context, 14))
        }
        container.addView(box, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(context, 12) })
        line(box, title, bold = true, large = true)
        if (kind != null) {
            line(box, "Saved ${formatTime(OfflineCache.savedAt(context, kind))}", muted = true)
        }
        return box
    }

    private fun roster(box: LinearLayout, members: JSONArray?) {
        if (members == null || members.length() == 0) return
        line(box, "Roster", bold = true)
        for (i in 0 until members.length()) {
            val m = members.getJSONObject(i)
            line(box, "• ${m.optString("name")} — ${m.optString("role")}")
        }
    }

    private fun line(box: LinearLayout, text: String, bold: Boolean = false, large: Boolean = false, muted: Boolean = false): View {
        val context = box.context
        val view = TextView(context).apply {
            this.text = text
            textSize = if (large) 18f else 15f
            if (bold) setTypeface(typeface, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(context, if (muted) R.color.muted else R.color.ink))
            setPadding(0, dp(context, 3), 0, dp(context, 3))
        }
        box.addView(view)
        return view
    }
}
