package org.penultimate.app.data

import android.Manifest
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import kotlinx.serialization.json.JsonObject
import org.penultimate.app.MainActivity
import org.penultimate.app.R
import org.penultimate.format.io.Folder
import org.penultimate.format.json.Py
import org.penultimate.format.model.Agenda
import java.io.File
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.concurrent.thread

/**
 * A notification before each event of the notebook's schedule, and one a day
 * about to-dos that have waited for over a week, made on the phone itself. One alarm is set at a time, for the next one due: [update]
 * shows what is due and sets the following, and runs after anything that can
 * change the answer (an edit, a sync round, a restart, a clock change).
 */
object Reminders {
    /** One event on one day, and when to speak up about it. The key names the time too: a moved event is due again. */
    class Reminder(val key: String, val day: LocalDate, val at: Instant, val start: Instant, val end: Instant, val title: String, val text: String,
        /** The day's one about old to-dos, not an event's. */
        val todos: Boolean = false)

    /** Opens the app on this day of the schedule. */
    const val EXTRA_DAY = "day"
    /** Opens the app on the top of Home. */
    const val EXTRA_HOME = "home"
    /** Minutes before the event: the ones offered at a tap, and the most that can be typed. */
    val LEADS = listOf(0, 5, 10, 15, 30, 60)
    const val MAX_LEAD = 30 * 24 * 60

    private const val OLD_DAYS = 7L
    /** To-dos spelled out in the notification. */
    private const val NAMED = 3
    private const val EVENTS = "events"
    private const val TODOS = "todos"
    private const val SHOWN = "shown"
    /** An alarm can come late; one for an event already going on is only worth showing this long after. */
    private const val LATE_S = 15 * 60L
    /** A year and a bit, so a yearly event is found; most often the first days have one. */
    private const val LOOK_AHEAD_DAYS = 370L
    private val DATE = DateTimeFormatter.ofPattern("EEE d MMM", Locale.UK)

    /** What is due at [now], and when the next one after that is. Null for [lead] or [todoMinute] leaves out events or to-dos. */
    fun plan(agenda: Agenda, now: Instant, lead: Int?, todoMinute: Int?, zone: ZoneId): Pair<List<Reminder>, Instant?> {
        val today = now.atZone(zone).toLocalDate()
        val due = ArrayList<Reminder>()
        var next: Instant? = null
        val leadS = (lead ?: 0) * 60L
        // From yesterday: a late alarm for an event just before midnight.
        for (ahead in -1L..LOOK_AHEAD_DAYS + leadS / 86_400) {
            val day = today.plusDays(ahead)
            // A later day's event can be due first, as its reminder comes up to a lead before that day.
            if (next != null && day.atStartOfDay(zone).toInstant().minusSeconds(leadS) >= next) break
            val reminders = (if (lead == null) emptyList() else agenda.eventsOn(day).map { reminder(it, day, lead, zone) }) +
                listOfNotNull(todoMinute?.let { oldTodos(agenda, day, it, zone) })
            due += reminders.filter { it.at <= now && (now < it.start || (now < it.end && now < it.at.plusSeconds(LATE_S))) }
            next = (reminders.map { it.at }.filter { it > now } + listOfNotNull(next)).minOrNull()
        }
        return due to next
    }

    /** The one for [day], due until midnight; none when nothing has waited that long. */
    private fun oldTodos(agenda: Agenda, day: LocalDate, minute: Int, zone: ZoneId): Reminder? {
        val at = day.atTime(minute / 60, minute % 60)
        val old = agenda.waitingTodos(at.minusDays(OLD_DAYS).atZone(zone).toEpochSecond().toDouble()).map { Py.string(it["text"]).orEmpty() }
        if (old.isEmpty()) return null
        val midnight = day.plusDays(1).atStartOfDay(zone).toInstant()
        val more = if (old.size > NAMED) listOf("and ${old.size - NAMED} more") else emptyList()
        return Reminder("$TODOS/$day", day, at.atZone(zone).toInstant(), midnight, midnight,
            (if (old.size == 1) "1 to-do has" else "${old.size} to-dos have") + " been waiting for over a week",
            (old.take(NAMED) + more).joinToString("\n"), todos = true)
    }

    private fun reminder(e: JsonObject, day: LocalDate, lead: Int, zone: ZoneId): Reminder {
        val from = Py.toInt(e["start"]) ?: 0L
        val to = maxOf(from, Py.toInt(e["end"]) ?: 0L)
        fun at(minutes: Long) = day.atStartOfDay().plusMinutes(minutes).atZone(zone).toInstant()
        fun clock(minutes: Long) = "%02d:%02d".format(minutes / 60, minutes % 60)
        val due = at(from).minusSeconds(lead * 60L)
        val date = if (due.atZone(zone).toLocalDate() == day) "" else "${day.format(DATE)}, "
        return Reminder(
            "${Py.string(e["uid"])}/$day/$from", day, due, at(from), at(maxOf(to, from + 1)),
            Py.string(e["title"])?.trim().orEmpty().ifEmpty { "Event" },
            listOf(date + if (to > from) "${clock(from)} – ${clock(to)}" else clock(from), Py.string(e["location"])?.trim().orEmpty())
                .filter { it.isNotEmpty() }.joinToString(" · "),
        )
    }

    fun allowed(context: Context) = context.getSystemService(NotificationManager::class.java).areNotificationsEnabled() &&
        (Build.VERSION.SDK_INT < 33 || context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED)

    /** Without Android's "Alarms & reminders" permission an alarm may come up to an hour late. */
    fun onTime(context: Context) = context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()

    /** [update] from the main thread. */
    fun updateSoon(context: Context) {
        thread { update(context) }
    }

    /** Shows what is due and not shown yet, takes back what no longer holds, and sets the next alarm. Reads the notebook: off the main thread. */
    @Synchronized
    fun update(context: Context) {
        val settings = Settings.get(context)
        val file = File(NotebookStore(context).folder, Folder.AGENDA)
        // There but unreadable: leave everything as it is rather than take it for an empty schedule.
        val lead = settings.remindLead.takeIf { settings.remind }
        val minute = settings.remindTodosAt.takeIf { settings.remindTodos }
        val agenda = if ((lead == null && minute == null) || !file.exists()) Agenda.read(null) else Folder.readObject(file)?.let(Agenda::parse) ?: return
        val (due, next) = plan(agenda, Instant.now(), lead, minute, ZoneId.systemDefault())

        val manager = context.getSystemService(NotificationManager::class.java)
        val prefs = context.getSharedPreferences("reminders", Context.MODE_PRIVATE)
        val shown = prefs.getStringSet(SHOWN, emptySet())!!
        val keys = due.map { it.key }.toSet()
        for (gone in shown - keys) manager.cancel(gone, 0)
        if (allowed(context)) for (r in due) if (r.key !in shown) manager.notify(r.key, 0, notification(context, manager, r))
        // The to-dos' one comes once a day, whatever is ticked and unticked after it.
        prefs.edit().putStringSet(SHOWN, keys + shown.filter { it == "$TODOS/${LocalDate.now()}" }).apply()

        val alarms = context.getSystemService(AlarmManager::class.java)
        val alarm = PendingIntent.getBroadcast(context, 0, Intent(context, ReminderReceiver::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        when {
            next == null -> alarms.cancel(alarm)
            alarms.canScheduleExactAlarms() -> alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next.toEpochMilli(), alarm)
            else -> alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next.toEpochMilli(), alarm)
        }
    }

    private fun notification(context: Context, manager: NotificationManager, r: Reminder): Notification {
        // Old to-dos make no sound; an event about to start does.
        manager.createNotificationChannel(
            if (r.todos) NotificationChannel(TODOS, context.getString(R.string.channel_todos), NotificationManager.IMPORTANCE_LOW)
            else NotificationChannel(EVENTS, context.getString(R.string.channel_events), NotificationManager.IMPORTANCE_HIGH))
        val target = Intent(context, MainActivity::class.java)
        val open = PendingIntent.getActivity(context, r.key.hashCode(),
            if (r.todos) target.putExtra(EXTRA_HOME, true) else target.putExtra(EXTRA_DAY, r.day.toString()),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(context, if (r.todos) TODOS else EVENTS)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(r.title)
            .setContentText(r.text.replace("\n", " · "))
            .setStyle(Notification.BigTextStyle().bigText(r.text))
            // The start, so Android's own "in 10 min" beside the app's name keeps counting.
            .setWhen(r.start.toEpochMilli()).setShowWhen(!r.todos)
            .setCategory(if (r.todos) Notification.CATEGORY_REMINDER else Notification.CATEGORY_EVENT)
            .setContentIntent(open)
            .setAutoCancel(true)
            .setTimeoutAfter(maxOf(1L, r.end.toEpochMilli() - System.currentTimeMillis()))
            .build()
    }
}

/** The alarm itself, and what makes Android drop alarms or shifts them: a restart, an update, the clock, the exact-alarm permission. */
class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val pending = goAsync()
        thread {
            try {
                Reminders.update(context.applicationContext)
            } finally {
                pending.finish()
            }
        }
    }
}
