package app.squadsync.android

import android.content.Context
import java.io.File

/**
 * What the phone keeps for offline use. The web UI hands over a copy of what it just loaded:
 *   profile   - the signed-in user's profile
 *   pass      - the "offline pass": my teams, my role, session time, roster and join code
 *   project   - the last project page opened
 *   dashboard - the last captain dashboard opened
 * Each entry is encrypted with the Keystore key and stamped with when it was saved.
 * Everything is deleted on sign-out.
 */
object OfflineCache {
    val KINDS = setOf("profile", "pass", "project", "dashboard")
    private const val MAX_CHARS = 300_000

    private fun dir(context: Context) = File(context.filesDir, "offline").apply { mkdirs() }
    private fun times(context: Context) = context.getSharedPreferences("offline_times", Context.MODE_PRIVATE)

    fun save(context: Context, kind: String, json: String) {
        if (kind !in KINDS || json.length > MAX_CHARS) return
        File(dir(context), kind).writeText(SessionStore(context).seal(json))
        times(context).edit().putLong(kind, System.currentTimeMillis()).apply()
    }

    /** The saved JSON text, or null if nothing was saved (or it can no longer be decrypted). */
    fun load(context: Context, kind: String): String? {
        val file = File(dir(context), kind)
        return if (file.exists()) SessionStore(context).unseal(file.readText()) else null
    }

    fun savedAt(context: Context, kind: String): Long = times(context).getLong(kind, 0L)

    fun lastSync(context: Context): Long = KINDS.maxOf { savedAt(context, it) }

    fun clear(context: Context) {
        dir(context).listFiles()?.forEach { it.delete() }
        times(context).edit().clear().apply()
    }
}
