package app.squadsync.android

import android.content.Context
import android.util.Log
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * Firebase Cloud Messaging, started by hand from four build settings instead of google-services.json,
 * so the repository holds no Firebase file and the app builds and runs with push switched off.
 */
object Push {
    private val scope = CoroutineScope(Dispatchers.IO)
    private fun prefs(context: Context) = context.getSharedPreferences("push", Context.MODE_PRIVATE)

    val configured: Boolean
        get() = listOf(BuildConfig.FIREBASE_PROJECT_ID, BuildConfig.FIREBASE_APP_ID,
            BuildConfig.FIREBASE_API_KEY, BuildConfig.FIREBASE_SENDER_ID).all { it.isNotBlank() }

    private fun ensureFirebase(context: Context): Boolean {
        if (!configured) return false
        return try {
            if (FirebaseApp.getApps(context).isEmpty()) {
                FirebaseApp.initializeApp(context.applicationContext, FirebaseOptions.Builder()
                    .setProjectId(BuildConfig.FIREBASE_PROJECT_ID)
                    .setApplicationId(BuildConfig.FIREBASE_APP_ID)
                    .setApiKey(BuildConfig.FIREBASE_API_KEY)
                    .setGcmSenderId(BuildConfig.FIREBASE_SENDER_ID)
                    .build())
            }
            true
        } catch (e: Exception) {
            Log.w("SquadSyncPush", "Firebase could not start: ${e.javaClass.simpleName}")
            false
        }
    }

    /** Ask FCM for this install's token and tell our backend which user it belongs to. */
    fun registerDevice(context: Context) {
        val app = context.applicationContext
        if (!ensureFirebase(app)) return
        FirebaseMessaging.getInstance().token
            .addOnSuccessListener { fcmToken -> sendToBackend(app, fcmToken) }
            .addOnFailureListener { prefs(app).edit().putBoolean("registered", false).apply() }
    }

    fun sendToBackend(context: Context, fcmToken: String) {
        prefs(context).edit().putString("fcm_token", fcmToken).apply()
        val session = SessionStore(context).token() ?: return       // signed out: register after the next sign-in
        scope.launch {
            val ok = runCatching {
                Api.call(AppSettings.backendUrl(context), "POST", "/api/devices", session,
                    JSONObject().put("token", fcmToken).put("platform", "android"))
            }.isSuccess
            prefs(context).edit().putBoolean("registered", ok).apply()
        }
    }

    /** On sign-out: stop pushes for this account reaching this phone. Best effort. */
    fun unregisterDevice(context: Context, baseUrl: String, session: String) {
        val fcmToken = prefs(context).getString("fcm_token", null) ?: return
        prefs(context).edit().putBoolean("registered", false).apply()
        scope.launch {
            runCatching { Api.call(baseUrl, "POST", "/api/devices/unregister", session, JSONObject().put("token", fcmToken)) }
        }
    }

    /** One honest sentence about push on this phone, shown in settings and in the web inbox. */
    fun summary(context: Context): String = when {
        !configured -> "Remote push is not set up in this build (no Firebase settings). New invitations still arrive in the inbox."
        !Notifier.allowed(context) -> "Notifications are turned off for SquadSync on this phone."
        prefs(context).getBoolean("registered", false) -> "This phone is registered for remote push."
        else -> "Remote push is set up, but this phone is not registered with the server yet."
    }
}

/** Receives remote pushes (data messages) and token changes from Firebase. */
class PushService : FirebaseMessagingService() {
    override fun onNewToken(token: String) = Push.sendToBackend(applicationContext, token)

    override fun onMessageReceived(message: RemoteMessage) {
        val data = message.data
        if (SessionStore(applicationContext).token() == null) return        // signed out: show nothing
        Notifier.show(applicationContext, Notifier.Source.PUSH,
            data["title"] ?: "SquadSync", data["body"].orEmpty(), data["invitation_id"]?.toIntOrNull(),
            route = data["route"], key = data["note_id"]?.toIntOrNull())
    }
}
