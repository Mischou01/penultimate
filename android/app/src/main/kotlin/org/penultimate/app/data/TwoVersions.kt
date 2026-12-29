package org.penultimate.app.data

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.penultimate.app.MainActivity
import org.penultimate.app.R
import org.penultimate.format.io.Conflicts

/**
 * A notification while pages wait for a choice between two versions
 * ([Conflicts]): once per copy, and only with the app away, since Home's card
 * says the same. Gone once everything is decided, here or on another device.
 */
object TwoVersions {
    private const val CHANNEL = "two_versions"
    private const val TOLD = "two_versions"

    /** [away]: the app is not on screen. Reads the notebook: off the main thread. */
    @Synchronized
    fun update(context: Context, away: Boolean) {
        val store = NotebookStore(context)
        val waiting = if (Settings.get(context).tellTwoVersions && store.exists()) Conflicts.list(store.folder) else emptyList()
        val manager = context.getSystemService(NotificationManager::class.java)
        if (waiting.isEmpty()) manager.cancel(CHANNEL, 0)
        val prefs = context.getSharedPreferences("reminders", Context.MODE_PRIVATE)
        val names = waiting.map { it.file.name }.toSet()
        val told = prefs.getStringSet(TOLD, emptySet())!!
        val say = away && (names - told).isNotEmpty() && Reminders.allowed(context)
        if (say) manager.notify(CHANNEL, 0, notification(context, manager, waiting.distinctBy { it.uid }.map { it.title.ifBlank { "Untitled" } }))
        val now = if (say) names else told intersect names
        if (now != told) prefs.edit().putStringSet(TOLD, now).apply()
    }

    private fun notification(context: Context, manager: NotificationManager, titles: List<String>): Notification {
        manager.createNotificationChannel(NotificationChannel(CHANNEL, context.getString(R.string.channel_two_versions), NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(context, CHANNEL.hashCode(),
            Intent(context, MainActivity::class.java).putExtra(Reminders.EXTRA_HOME, true),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(if (titles.size == 1) "“${titles[0]}” has two versions" else "${titles.size} pages have two versions")
            .setContentText("Choose which one to keep.")
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
    }
}
