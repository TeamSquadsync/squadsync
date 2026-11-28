package app.squadsync.android

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat

/**
 * Shows system notifications. Every notification says where it came from, so a local one
 * can never be mistaken for a verified remote push:
 *   PUSH  - delivered by Firebase Cloud Messaging
 *   INBOX - the open app noticed a new inbox item (no remote push involved)
 *   TEST  - the "local test" button in settings
 */
object Notifier {
    enum class Source(val label: String) {
        PUSH("Remote push"),
        INBOX("Inbox update · not a remote push"),
        TEST("Local test · not a remote push"),
    }

    const val EXTRA_INVITATION_ID = "invitation_id"
    private const val CHANNEL = "invitations"
    private const val TEST_ID = 900_000

    fun allowed(context: Context): Boolean {
        val granted = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        return granted && NotificationManagerCompat.from(context).areNotificationsEnabled()
    }

    private fun ensureChannel(context: Context) {
        val channel = NotificationChannel(CHANNEL, context.getString(R.string.channel_invitations),
            NotificationManager.IMPORTANCE_HIGH).apply { description = context.getString(R.string.channel_invitations_about) }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    /** @return false when notifications are switched off for the app (the inbox still has the item). */
    fun show(context: Context, source: Source, title: String, body: String, invitationId: Int?): Boolean {
        if (!allowed(context)) return false
        ensureChannel(context)
        // Tapping opens the app on the invitation this notification is about.
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        if (invitationId != null) open.putExtra(EXTRA_INVITATION_ID, invitationId)
        val id = invitationId ?: TEST_ID      // one notification per invitation: a push and an inbox update never stack
        val tap = PendingIntent.getActivity(context, id, open,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setColor(ContextCompat.getColor(context, R.color.brand))
            .setContentTitle(title.take(120))
            .setContentText(body.take(300))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(300)))
            .setSubText(source.label)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(tap)
            .build()
        return try {
            NotificationManagerCompat.from(context).notify(id, notification)
            true
        } catch (e: SecurityException) {
            false
        }
    }

    fun showTest(context: Context): Boolean = show(context, Source.TEST, "SquadSync test notification",
        "This was created on this phone. It does not prove that remote push works.", null)

    fun cancelAll(context: Context) = NotificationManagerCompat.from(context).cancelAll()
}
