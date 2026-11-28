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
    const val EXTRA_ROUTE = "route"

    /** Only our own screen addresses are accepted, for example "#/project/3/meetings". */
    fun safeRoute(route: String?): String? = route?.takeIf { Regex("^#/[A-Za-z0-9/_-]{1,80}$").matches(it) }
    private const val CHANNEL = "invitations"
    private const val TEST_ID = 900_000
    private const val SUMMARY_ID = 900_001
    private const val GROUP = "squadsync_inbox"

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
    fun show(context: Context, source: Source, title: String, body: String, invitationId: Int?,
             route: String? = null, key: Int? = null): Boolean {
        if (!allowed(context)) return false
        ensureChannel(context)
        // Tapping opens the app on the screen this notification is about (an invitation, tasks, meetings).
        val target = safeRoute(route) ?: invitationId?.let { "#/invitation/$it" }
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        if (target != null) open.putExtra(EXTRA_ROUTE, target)
        // One notification per event: a push and an inbox update for the same thing replace each other.
        val id = invitationId ?: key?.let { 100_000 + it } ?: TEST_ID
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
            .setGroup(GROUP)
            .build()
        // When there are several, Android stacks them into one bundle. Tapping the collapsed bundle
        // cannot say which one was meant, so the bundle itself opens the Inbox, where all of them are.
        val inbox = PendingIntent.getActivity(context, SUMMARY_ID,
            Intent(context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(EXTRA_ROUTE, "#/inbox"),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val bundle = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setColor(ContextCompat.getColor(context, R.color.brand))
            .setContentTitle(context.getString(R.string.app_name))
            .setContentText("Open your inbox")
            .setGroup(GROUP)
            .setGroupSummary(true)
            .setAutoCancel(true)
            .setContentIntent(inbox)
            .build()
        return try {
            NotificationManagerCompat.from(context).notify(id, notification)
            NotificationManagerCompat.from(context).notify(SUMMARY_ID, bundle)
            true
        } catch (e: SecurityException) {
            false
        }
    }

    fun showTest(context: Context): Boolean = show(context, Source.TEST, "SquadSync test notification",
        "This was created on this phone. It does not prove that remote push works.", null)

    fun cancelAll(context: Context) = NotificationManagerCompat.from(context).cancelAll()
}
