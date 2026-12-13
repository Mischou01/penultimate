package org.penultimate.app.data

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.provider.CalendarContract
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.penultimate.format.calendar.CalendarRef
import org.penultimate.format.calendar.Ical
import org.penultimate.format.calendar.OutsideEvent
import org.penultimate.format.io.Folder
import org.penultimate.format.json.Py
import org.penultimate.format.json.PyJson
import org.penultimate.format.model.Calendars
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * Other calendars' events for Today, the day view and the widgets, as the
 * laptop's Start page shows them: the app's calendars by their iCal links, and
 * the calendars this phone already syncs, read straight from Android's
 * calendar store. Only ever read, never changed.
 *
 * The list is this phone's (`files/calendars/calendars.json`); the notebook
 * carries a copy so it reaches the other devices, merged both ways whenever
 * the notebook is read again. Each link is kept on this phone, sealed.
 */
class OutsideCalendars private constructor(private val context: Context) {
    /** One of the notebook's calendars as Settings lists it. */
    data class Listed(val account: String, val calendar: CalendarRef, val linked: Boolean, val shown: Boolean, val status: String)
    /** One of the phone's own calendars. */
    data class OnPhone(val id: Long, val name: String, val account: String, val colour: String, val shown: Boolean)

    private val dir = File(context.filesDir, "calendars")
    private val prefs = context.getSharedPreferences("calendars", Context.MODE_PRIVATE)
    private val worker = Executors.newSingleThreadExecutor()
    private val zone get() = ZoneId.systemDefault()

    /** Bumped when what there is to show changed: read [eventsOn] again. */
    var version by mutableIntStateOf(0); private set
    var refreshing by mutableStateOf(false); private set

    private val deviceFile = File(dir, Calendars.FILE_NAME)
    @Volatile private var list: Calendars = Calendars.parse(deviceFile.takeIf { it.isFile }?.readText())
    /** The notebook's uid, to show only the calendars meant for it. */
    @Volatile var notebook = ""; private set
    private val parsed = ConcurrentHashMap<String, Ical>()
    private val weeks = ConcurrentHashMap<LocalDate, List<OutsideEvent>>()

    private fun box(account: String) = TokenBox(File(dir, "$account.link"), alias = "calendar-links")
    private fun meta(account: String): JsonObject = runCatching { PyJson.parse(File(dir, "$account.json").readText()) as JsonObject }
        .getOrDefault(JsonObject(emptyMap()))

    private fun hidden() = prefs.getStringSet(HIDDEN, emptySet())!!
    private fun onPhoneShown() = prefs.getStringSet(PHONE_SHOWN, emptySet())!!

    private fun changed() {
        weeks.clear()
        android.os.Handler(android.os.Looper.getMainLooper()).post { version++ }
    }

    /** The notebook's copy taken up, without writing anything (the widgets). */
    fun reload(store: NotebookStore) {
        notebook = Py.string(Folder.readObject(File(store.folder, Folder.WORKSPACE))?.get("uid")).orEmpty()
        list = Calendars.combine(list, store.calendars())
        parsed.keys.retainAll(list.all().map { it.first }.toSet())
        changed()
    }

    /** As [reload], and both copies written where they differ: after a round, or at the start. */
    fun settle(store: NotebookStore, sync: Sync) = sync.quietly { settleNow(store).also { changed() } }

    /** On [Sync]'s thread, as every write into the notebook. True when the notebook's copy was written. */
    private fun settleNow(store: NotebookStore): Boolean {
        val workspace = Folder.readObject(File(store.folder, Folder.WORKSPACE))
        notebook = Py.string(workspace?.get("uid")).orEmpty()
        val copy = File(store.folder, Folder.CALENDARS)
        var merged = Calendars.combine(list, store.calendars())
        if (workspace != null) merged = merged.met(notebook, Py.string(workspace["title"]).orEmpty(), now())
        list = merged
        parsed.keys.retainAll(merged.all().map { it.first }.toSet())
        val text = merged.text()
        dir.mkdirs()
        if (deviceFile.takeIf { it.isFile }?.readText() != text) Folder.writeAtomic(deviceFile, text)
        // A notebook gets a copy once there is something to carry.
        if (workspace == null || copy.takeIf { it.isFile }?.readText() == text ||
            (merged.accounts.isEmpty() && merged.removed.isEmpty() && !copy.isFile)) return false
        store.editCalendars { merged }
        return true
    }

    private fun edit(store: NotebookStore, sync: Sync, change: (Calendars) -> Calendars) = sync.edit {
        list = change(list)
        settleNow(store)
        changed()
    }

    /** The notebooks a calendar can be limited to, as (uid, title), this one first. */
    fun notebooks(): List<Pair<String, String>> = list.knownNotebooks().sortedBy { it.first != notebook }

    // ── What is shown ────────────────────────────────────────────────

    /** The shown calendars' events on [day], all-day ones first. */
    fun eventsOn(day: LocalDate): List<OutsideEvent> {
        val monday = day.minusDays(day.dayOfWeek.value - 1L)
        val week = weeks.getOrPut(monday) { readWeek(monday) }
        return week.filter { it.day == day }
    }

    private fun readWeek(monday: LocalDate): List<OutsideEvent> {
        val next = monday.plusDays(7)
        val out = ArrayList<OutsideEvent>()
        val hidden = hidden()
        for ((account, _, calendar) in list.all()) {
            if (calendar.uid in hidden || !Calendars.showsIn(calendar, notebook)) continue
            val ical = parsed[account] ?: runCatching { Ical.parse(File(dir, "$account.ics").readText()) }.getOrNull()?.also { parsed[account] = it }
            ical?.expand(monday, next, zone, calendar)?.values?.forEach { out += it }
        }
        out += phoneEvents(monday, next)
        return out.sortedWith(compareBy({ !it.allDay }, { it.start }, { it.end }, { it.title }))
    }

    // ── The notebook's calendars ─────────────────────────────────────

    fun listed(): List<Listed> = list.all().map { (account, _, calendar) ->
        val linked = box(account).exists()
        Listed(account, calendar, linked, calendar.uid !in hidden(), status(account, linked))
    }

    private fun status(account: String, linked: Boolean): String {
        if (!linked) return "Added on another device. Paste its link to show it here."
        val m = meta(account)
        (m["error"] as? JsonPrimitive)?.content?.let { return "Couldn't refresh: $it" }
        val checked = (m["checked"] as? JsonPrimitive)?.content?.toDoubleOrNull() ?: return if (refreshing) "Refreshing…" else "Not refreshed yet."
        val at = Instant.ofEpochMilli((checked * 1000).toLong()).atZone(zone)
        val day = if (at.toLocalDate() == LocalDate.now()) "today" else "on ${at.format(DateTimeFormatter.ofPattern("d MMM", Locale.UK))}"
        return "Refreshed $day at ${at.format(DateTimeFormatter.ofPattern("HH:mm"))}."
    }

    /** Adds a calendar by its link; the list goes through [sync] like every write into the notebook. */
    fun add(store: NotebookStore, sync: Sync, link: String, name: String) {
        val url = httpUrl(link) ?: return
        val uid = UUID.randomUUID().toString().replace("-", "")
        dir.mkdirs()
        box(uid).write(url)
        edit(store, sync) { it.addIcal(name.trim().ifEmpty { "Calendar" }, uid, now()) }
        sync.edit { worker.execute { fetch(store, sync, listOf(uid), unnamed = name.isBlank()) } }
    }

    fun paste(store: NotebookStore, sync: Sync, account: String, link: String) {
        val url = httpUrl(link) ?: return
        dir.mkdirs()
        box(account).write(url)
        worker.execute { fetch(store, sync, listOf(account)) }
    }

    fun rename(sync: Sync, store: NotebookStore, calendar: String, name: String) {
        if (name.isBlank()) return
        edit(store, sync) { it.change(calendar, now(), name = name.trim()) }
    }

    fun recolour(sync: Sync, store: NotebookStore, calendar: String, colour: String) {
        edit(store, sync) { it.change(calendar, now(), colour = colour) }
    }

    /** Limits a calendar to [notebooks]; none is all of them. */
    fun showIn(sync: Sync, store: NotebookStore, calendar: String, notebooks: List<String>) =
        edit(store, sync) { it.change(calendar, now(), notebooks = notebooks) }

    /** Off the list on every device; this phone's link and copy go too. */
    fun remove(sync: Sync, store: NotebookStore, account: String) {
        edit(store, sync) { it.removeAccount(account, now()) }
        sync.edit {
            box(account).forget()
            for (suffix in listOf(".ics", ".json")) File(dir, account + suffix).delete()
            parsed.remove(account)
            changed()
        }
    }

    fun setShown(calendar: String, shown: Boolean) {
        val hidden = hidden().toMutableSet()
        if (shown) hidden -= calendar else hidden += calendar
        prefs.edit().putStringSet(HIDDEN, hidden).apply()
        changed()
    }

    /**
     * Fetches the feeds on a thread of its own, each only if it changed since
     * the copy here. [why] as on the laptop: "manual" always, "open" unless
     * Wi-Fi only on mobile data, and only half an hour after the last time.
     */
    fun refresh(store: NotebookStore, sync: Sync, why: String = "open") {
        val settings = Settings.get(context)
        if (why != "manual" && settings.wifiOnly &&
            context.getSystemService(ConnectivityManager::class.java).isActiveNetworkMetered) return
        val stale = list.all().map { it.first }.distinct().filter { account ->
            val checked = (meta(account)["checked"] as? JsonPrimitive)?.content?.toDoubleOrNull() ?: 0.0
            why == "manual" || now() - checked > STALE_S || meta(account)["error"] != null
        }
        if (stale.isNotEmpty()) worker.execute { fetch(store, sync, stale) }
    }

    private fun fetch(store: NotebookStore, sync: Sync, accounts: List<String>, unnamed: Boolean = false) {
        android.os.Handler(android.os.Looper.getMainLooper()).post { refreshing = true; version++ }
        for (account in accounts) {
            val link = box(account).read() ?: continue
            val old = meta(account)
            fun keep(error: String? = null, etag: String? = null, modified: String? = null) {
                val m = buildJsonObject {
                    put("etag", etag ?: (old["etag"] as? JsonPrimitive)?.content ?: "")
                    put("modified", modified ?: (old["modified"] as? JsonPrimitive)?.content ?: "")
                    if (error == null) put("checked", now()) else {
                        (old["checked"] as? JsonPrimitive)?.content?.toDoubleOrNull()?.let { put("checked", it) }
                        put("error", error)
                    }
                }
                File(dir, "$account.json").writeText(m.toString())
            }
            val host = runCatching { URL(link).host }.getOrDefault("the server")
            try {
                val c = URL(link).openConnection() as HttpURLConnection
                c.connectTimeout = 30_000
                c.readTimeout = 30_000
                c.setRequestProperty("User-Agent", "Penultimate")
                (old["etag"] as? JsonPrimitive)?.content?.takeIf { it.isNotEmpty() }?.let { c.setRequestProperty("If-None-Match", it) }
                (old["modified"] as? JsonPrimitive)?.content?.takeIf { it.isNotEmpty() }?.let { c.setRequestProperty("If-Modified-Since", it) }
                when (val code = c.responseCode) {
                    304 -> keep()
                    in 200..299 -> {
                        val text = c.inputStream.use { it.readBytes() }.decodeToString()
                        val ical = runCatching { Ical.parse(text) }.getOrNull()
                        if (ical == null) keep(error = "What's at the link isn't a calendar (an iCal file).")
                        else {
                            File(dir, "$account.ics").writeText(text)
                            parsed[account] = ical
                            keep(etag = c.getHeaderField("ETag") ?: "", modified = c.getHeaderField("Last-Modified") ?: "")
                            if (unnamed && ical.name.isNotEmpty()) edit(store, sync) { it.change(account, now(), name = ical.name) }
                        }
                    }
                    401, 403 -> keep(error = "$host refused the link. It may have been reset: copy it again.")
                    404, 410 -> keep(error = "$host has nothing at that link any more.")
                    else -> keep(error = "$host answered with an error ($code).")
                }
                c.disconnect()
            } catch (e: Exception) {
                keep(error = "Couldn't reach $host.")
            }
        }
        android.os.Handler(android.os.Looper.getMainLooper()).post { refreshing = false }
        changed()
    }

    // ── The phone's own calendars ────────────────────────────────────

    fun canReadPhone() = context.checkSelfPermission(Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED

    fun onPhone(): List<OnPhone> {
        if (!canReadPhone()) return emptyList()
        val shown = onPhoneShown()
        val out = ArrayList<OnPhone>()
        context.contentResolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            arrayOf(CalendarContract.Calendars._ID, CalendarContract.Calendars.CALENDAR_DISPLAY_NAME,
                CalendarContract.Calendars.ACCOUNT_NAME, CalendarContract.Calendars.CALENDAR_COLOR),
            "${CalendarContract.Calendars.VISIBLE} = 1", null, null,
        )?.use { c ->
            while (c.moveToNext()) {
                val id = c.getLong(0)
                out += OnPhone(id, c.getString(1) ?: "", c.getString(2) ?: "", hex(c.getInt(3)), id.toString() in shown)
            }
        }
        return out
    }

    fun setPhoneShown(id: Long, shown: Boolean) {
        val set = onPhoneShown().toMutableSet()
        if (shown) set += id.toString() else set -= id.toString()
        prefs.edit().putStringSet(PHONE_SHOWN, set).apply()
        changed()
    }

    private fun phoneEvents(first: LocalDate, last: LocalDate): List<OutsideEvent> {
        val shown = onPhoneShown()
        if (shown.isEmpty() || !canReadPhone()) return emptyList()
        val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().also {
            ContentUris.appendId(it, first.minusDays(1).atStartOfDay(zone).toInstant().toEpochMilli())
            ContentUris.appendId(it, last.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli())
        }.build()
        val out = ArrayList<OutsideEvent>()
        val cols = arrayOf(
            CalendarContract.Instances._ID, CalendarContract.Instances.TITLE, CalendarContract.Instances.BEGIN,
            CalendarContract.Instances.END, CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.EVENT_LOCATION,
            CalendarContract.Instances.DESCRIPTION, CalendarContract.Instances.CALENDAR_ID,
            CalendarContract.Instances.CALENDAR_DISPLAY_NAME, CalendarContract.Instances.DISPLAY_COLOR, CalendarContract.Instances.STATUS,
        )
        runCatching {
            context.contentResolver.query(uri, cols, null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val calendar = c.getLong(7).toString()
                    if (calendar !in shown || c.getInt(10) == CalendarContract.Events.STATUS_CANCELED) continue
                    val begin = Instant.ofEpochMilli(c.getLong(2))
                    val end = Instant.ofEpochMilli(c.getLong(3))
                    // All-day instances are midnight to midnight in UTC.
                    val pieces = if (c.getInt(4) == 1) Ical.allDay(begin.atOffset(ZoneOffset.UTC).toLocalDate(), end.atOffset(ZoneOffset.UTC).toLocalDate())
                    else Ical.timed(begin.atZone(zone).toLocalDateTime(), end.atZone(zone).toLocalDateTime())
                    for (p in pieces) if (p.day >= first && p.day < last) out += OutsideEvent(
                        "phone/${c.getLong(0)}/${p.day}", p.day, p.start, p.end, c.getString(1)?.trim().orEmpty().ifEmpty { "(No title)" },
                        c.getString(5)?.trim().orEmpty(), c.getString(6)?.trim().orEmpty().take(4000), p.allDay,
                        "phone:$calendar", c.getString(8) ?: "", hex(c.getInt(9)),
                    )
                }
            }
        }
        return out
    }

    companion object {
        private const val HIDDEN = "hidden"
        private const val PHONE_SHOWN = "phone_shown"
        private const val STALE_S = 30 * 60

        private fun now() = System.currentTimeMillis() / 1000.0
        private fun hex(argb: Int) = "#%06x".format(argb and 0xFFFFFF)

        /** The address to fetch: webcal:// is https://. Null for anything that isn't a web address. */
        fun httpUrl(link: String): String? {
            val t = link.trim()
            val fixed = Regex("^webcals?://", RegexOption.IGNORE_CASE).replace(t, "https://")
            return fixed.takeIf { Regex("^https?://[^/\\s]+", RegexOption.IGNORE_CASE).containsMatchIn(it) }
        }

        @Volatile private var instance: OutsideCalendars? = null

        fun get(context: Context): OutsideCalendars =
            instance ?: synchronized(this) { instance ?: OutsideCalendars(context.applicationContext).also { instance = it } }
    }
}

/** An outside event shaped as the agenda's own (the screens read those), marked as read-only. */
internal fun OutsideEvent.json(): JsonObject = buildJsonObject {
    put("uid", uid)
    put("day", day.toString())
    put("start", start)
    put("end", end)
    put("title", title)
    put("location", location)
    put("notes", notes)
    put("read_only", true)
    put("all_day", allDay)
    put("colour", colour)
    put("calendar_name", calendarName)
}
