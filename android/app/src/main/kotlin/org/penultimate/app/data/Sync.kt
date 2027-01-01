package org.penultimate.app.data

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.net.ConnectivityManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.penultimate.app.widget.Widgets
import org.penultimate.format.io.History
import org.penultimate.sync.CloudSync
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.penultimate.sync.Drive
import org.penultimate.sync.DriveError
import org.penultimate.sync.GDrive
import org.penultimate.sync.GoogleClient
import org.penultimate.sync.GoogleSignIn
import org.penultimate.sync.DriveFolder
import org.penultimate.sync.Item
import org.penultimate.sync.KDrive
import org.penultimate.sync.Mirror
import org.penultimate.sync.SyncError
import org.penultimate.sync.SyncState
import java.io.File
import java.security.KeyStore
import java.util.concurrent.CompletableFuture
import java.util.concurrent.Executors
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keeps the phone's notebook level with the one the laptop syncs to kDrive or Google Drive,
 * or with a folder on the phone that a sync app fills ([DeviceFolder]), both ways ([CloudSync]). When rounds run is a setting ([Settings.syncWhen]),
 * the laptop's three choices:
 * - automatically: [Settings.interval] minutes after the last round, counted
 *   across leaving and coming back (back after longer than that, at once),
 *   and from [SyncWorker] while the app is away;
 * - on opening and closing: coming back after more than [AWAY_MS], and on
 *   leaving if something made here is still to go out;
 * - only by hand.
 * In the first two, an edit made here goes out [EDIT_DELAY_MS] after the last
 * one (after [EDIT_MAX_MS] at the latest, however long the writing goes on)
 * unless a round took it first, and when the app is left. A pull down on Home
 * or "Sync now" always runs one.
 */
class Sync private constructor(private val context: Context, private val store: NotebookStore) {
    private val dir = File(context.filesDir, "sync")
    private val stateFile = File(dir, "state.json")
    private val token = TokenBox(File(dir, "token"))
    private val links = Links(context.filesDir)
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "sync").apply { isDaemon = true } }
    private val main = Handler(Looper.getMainLooper())
    private val settings = Settings.get(context)

    /** Where the notebook comes from ("Penultimate/Q13"), or null when not set up. */
    var source by mutableStateOf<String?>(null); private set
    /** "kDrive", "Google Drive" or "this phone": what [source] is on. */
    var providerLabel by mutableStateOf("kDrive"); private set
    var running by mutableStateOf(false); private set
    private var again = false
    var progress by mutableStateOf<Pair<Int, Int>?>(null); private set
    var error by mutableStateOf(""); private set
    var lastSync by mutableStateOf(0.0); private set
    /** Bumped after an agenda edit made outside the app (a widget), so it is read again. */
    var agendaVersion by mutableIntStateOf(0); private set
    /** Bumped after a round that changed files, so the notebook is read again. */
    var generation by mutableIntStateOf(0); private set

    /** A notebook kept on the phone besides the open one: [label] as [source] reads, on [provider] (null: not syncing). */
    class Kept(val slot: String, val label: String, val provider: String?)
    var kept by mutableStateOf<List<Kept>>(emptyList()); private set

    init {
        loaded()
    }

    /** What the screens show, read again from the open link and the kept ones. */
    private fun loaded() {
        val state = SyncState.load(stateFile)
        source = state.config["folder_label"]?.takeIf { state.config["folder_id"] != null && (state.config["provider"] == FOLDER || token.exists()) }
        providerLabel = LABELS[state.config["provider"]] ?: "kDrive"
        lastSync = state.lastSync
        error = state.lastError
        kept = links.list().map { k ->
            val provider = LABELS[k.config["provider"]]
            Kept(k.slot, k.config["folder_label"]?.takeIf { provider != null } ?: "A notebook not syncing", provider)
        }.sortedBy { it.label.lowercase() }
    }

    /** Written on the main thread, read on the sync one. */
    @Volatile private var visible = false
    /** When the last round ended (wall clock, ms); the saved one at first. */
    private var lastRoundMs = (lastSync * 1000).toLong()
    /** When the app last left the screen (monotonic, ms); 0 before it ever has. */
    private var leftMs = 0L
    /** Something made here waits to go out, since [editSinceMs] (monotonic). Main thread only. */
    private var editPending = false
    private var editSinceMs = 0L
    /** Told how it went once no round is running or asked for. Main thread only. */
    private val waiting = mutableListOf<(Boolean) -> Unit>()
    /** What the running round works from. */
    @Volatile private var inUse: SyncState? = null
    private val tick = Runnable { now(manual = false) }

    private fun intervalMs() = settings.interval * 60_000L

    /** In the automatic mode, the next round [Settings.interval] after the last one, or now when that has passed. */
    private fun schedule() {
        main.removeCallbacks(tick)
        if (!visible || settings.syncWhen != Settings.AUTO) return
        main.postDelayed(tick, (lastRoundMs + intervalMs() - System.currentTimeMillis())
            .coerceIn(0L, intervalMs())) // at most that, should the clock have been set back
    }

    /** The app is on screen. */
    fun start() {
        if (visible) return
        visible = true
        if (editPending) noteEdit()
        when (settings.syncWhen) {
            Settings.AUTO -> schedule()
            Settings.OPEN -> if (leftMs == 0L || SystemClock.elapsedRealtime() - leftMs > AWAY_MS) main.post { now(manual = false) }
        }
    }

    /** The app left the screen, and may be ended without another word: what was made here goes now. */
    fun stop() {
        if (!visible) return
        visible = false
        leftMs = SystemClock.elapsedRealtime()
        main.removeCallbacks(tick)
        // A choice left open on Home.
        worker.execute { runCatching { TwoVersions.update(context, away = !visible) } }
        // Also for a round still running, which would stop with the app.
        if (editPending || running) sendEditIn(0)
    }

    /** The sync settings changed: take up the new timing, and (un)schedule [SyncWorker]. */
    fun settingsChanged() {
        schedule()
        SyncWorker.schedule(context, settings, source != null, network = !onPhone)
    }

    /** Not now: by hand only, or Wi-Fi only on a metered network (a folder on the phone needs none). */
    private fun held(manual: Boolean): Boolean {
        if (manual) return false
        if (settings.syncWhen == Settings.HAND) return true
        return settings.wifiOnly && !onPhone && context.getSystemService(ConnectivityManager::class.java).isActiveNetworkMetered
    }

    /** The notebook changed: the widgets and notifications follow it. On the sync thread. */
    private fun showOutside() {
        Widgets.refresh(context)
        runCatching { Reminders.update(context) }
        runCatching { TwoVersions.update(context, away = !visible) }
    }

    /**
     * Runs [work] (a write into the notebook) on the sync thread, between
     * rounds and never during one, then syncs [EDIT_DELAY_MS] after the last
     * such edit ([EDIT_MAX_MS] after the first), unless a round has taken it by
     * then: a run of strokes or ticks goes out together.
     */
    fun edit(fromOutside: Boolean = false, work: () -> Unit) {
        worker.execute {
            runCatching(work)
            snapshotIfDue()
            showOutside()
            // Made on the home screen: the app, if open, reads the agenda again.
            if (fromOutside) main.post { agendaVersion++ }
        }
        if (Looper.myLooper() == main.looper) noteEdit() else main.post { noteEdit() }
    }

    private fun noteEdit() {
        val now = SystemClock.elapsedRealtime()
        if (!editPending) {
            editPending = true
            editSinceMs = now
        }
        sendEditIn(minOf(EDIT_DELAY_MS, editSinceMs + EDIT_MAX_MS - now).coerceAtLeast(0L))
    }

    private fun sendEditIn(ms: Long) {
        main.removeCallbacks(afterEdit)
        if (source == null || settings.syncWhen == Settings.HAND) return
        if (visible) main.postDelayed(afterEdit, ms) else SyncWorker.soon(context, settings, network = !onPhone, ms)
    }

    /**
     * [work] on the sync thread, where notebook writes happen, counting as an
     * edit only when it says it changed the notebook: reading things up after
     * a round must not set off another one.
     */
    internal fun quietly(work: () -> Boolean) = worker.execute { if (runCatching(work).getOrDefault(false)) edit {} }

    private val afterEdit = Runnable {
        // Held: until the network is a free one again.
        if (editPending) if (held(manual = false)) sendEditIn(EDIT_DELAY_MS) else now(manual = false)
    }

    // ── History (design §5.3): snapshots of the notebook on this phone ──

    /** When the last snapshot was taken (monotonic ms), on the sync thread only. */
    private var lastSnapshotMs = 0L
    private var opened = false

    private fun snapshot(label: String) {
        if (!settings.keepHistory || !store.exists()) return
        runCatching { History.snapshot(store.folder, label, System.currentTimeMillis() / 1000.0) }
        lastSnapshotMs = SystemClock.elapsedRealtime()
    }

    /**
     * A page a merge settled a clash against. Kept even with history off: it may
     * be the only copy of that edit left anywhere.
     */
    internal fun keepOverruled(raw: ByteArray) {
        if (!store.exists()) return
        runCatching { History.keepPageVersion(store.folder, raw, History.OVERRULED, System.currentTimeMillis() / 1000.0) }
    }

    /** After a write: at most every [SNAPSHOT_EVERY_MS], as the desktop's autosave does. */
    private fun snapshotIfDue() {
        if (lastSnapshotMs == 0L || SystemClock.elapsedRealtime() - lastSnapshotMs >= SNAPSHOT_EVERY_MS) snapshot(History.AUTOSAVE)
    }

    /** The app opened: the next reminder set, a snapshot, then the store aged down to its limits. Once per process. */
    fun opened() {
        if (opened) return
        opened = true
        worker.execute {
            runCatching { Reminders.update(context) }
            snapshot(History.OPEN)
            runCatching { History.prune(store.folder, System.currentTimeMillis() / 1000.0) }
        }
    }

    /** Bytes the phone's history takes. Blocks: call it off the main thread. */
    fun historyBytes(): Long = History.usage(store.folder)

    /** Forgets every snapshot on this phone (between rounds); [done] on the main thread. */
    fun clearHistory(done: () -> Unit) = worker.execute {
        runCatching { History.clear(store.folder) }
        main.post(done)
    }

    /**
     * A round now, unless [held]; [manual] is a pull down or "Sync now", which
     * always runs. [done] hears whether everything is level, once the rounds
     * asked for are over.
     */
    fun now(manual: Boolean = true, done: ((Boolean) -> Unit)? = null) {
        if (source == null || held(manual)) {
            done?.invoke(true)
            return
        }
        done?.let { waiting += it }
        if (running) {
            again = true // what changed meanwhile goes out right after
            return
        }
        running = true
        again = false
        // Edits written before this point go out with this round (the worker runs them first).
        val tookEdit = editPending
        editPending = false
        main.removeCallbacks(afterEdit)
        worker.execute {
            val result = round()
            main.post { ended(result, tookEdit) }
        }
    }

    private fun ended(result: Round, tookEdit: Boolean) {
        running = false
        progress = null
        lastRoundMs = System.currentTimeMillis()
        show(result)
        val failed = result.failure.isNotEmpty()
        if (source != null && (result.deferred || failed && tookEdit)) {
            if (!editPending) editSinceMs = SystemClock.elapsedRealtime()
            editPending = true
            // With the app away it is [SyncWorker] that tries again.
            if (visible) sendEditIn(if (failed) EDIT_MAX_MS else EDIT_DELAY_MS)
        }
        if (again) now(manual = false)
        if (running) return
        schedule()
        waiting.toList().also { waiting.clear() }.forEach { it(!failed && !result.deferred) }
    }

    /** A round for [SyncWorker], with the app closed or not; returns once it is done, true when nothing is left to do. */
    fun inBackground(): Boolean {
        val level = CompletableFuture<Boolean>()
        main.post { now(manual = false) { level.complete(it) } }
        return level.get()
    }

    private class Round(val changed: Boolean, val failure: String, val deferred: Boolean, val lastSync: Double)

    /** On the sync thread. */
    private fun round(): Round {
        val state = SyncState.load(stateFile).also { inUse = it }
        var changed = false
        var deferred = false
        var failure = ""
        try {
            val folder = DriveFolder(openDrive(state.config), state.config.getValue("folder_id"))
            val onProgress = { done: Int, total: Int -> main.post { progress = done to total }; Unit }
            // A phone that just joined becomes a copy of the cloud first, so
            // whatever sat here before (a pushed test copy) never mixes in.
            val report = if (state.files.isEmpty()) Mirror.pull(store.folder, folder, state, onProgress)
                else CloudSync.syncOnce(store.folder, folder, state, onProgress, beforeOverwrite = { snapshot(History.BEFORE_SYNC) }, keepVersion = ::keepOverruled)
            changed = report.downloaded + report.deletedHere + report.conflicts + report.merged > 0
            deferred = report.deferred.isNotEmpty()
        } catch (e: SyncError) {
            failure = e.message.orEmpty()
        } catch (e: DriveError) {
            failure = e.message.orEmpty()
        } catch (e: Exception) {
            failure = "Sync stopped: ${e.message ?: e.javaClass.simpleName}"
        }
        if (failure.isNotEmpty()) {
            state.lastError = failure
            runCatching { state.save() }
        }
        if (changed) showOutside()
        return Round(changed, failure, deferred, state.lastSync)
    }

    private fun show(result: Round) {
        error = result.failure
        if (result.failure.isEmpty()) lastSync = result.lastSync
        if (result.changed) generation++
    }

    /** The drive [config] names, signed in with what [token] keeps for it. */
    private fun openDrive(config: Map<String, String>): Drive {
        if (config["provider"] == FOLDER) return DeviceFolder(context, Uri.parse(config.getValue("tree")))
        val secret = token.read() ?: throw SyncError("No sign-in saved. Connect again.")
        if (config["provider"] != GDRIVE) return KDrive(secret, config.getValue("drive_id").toLong())
        val saved = Json.parseToJsonElement(secret).jsonObject
        fun field(key: String) = saved[key]?.jsonPrimitive?.content ?: throw SyncError("The Google sign-in saved here is incomplete. Connect again.")
        return GDrive(GoogleClient(field("client_id"), field("client_secret")), field("refresh_token"))
    }

    /** The notebooks the laptop syncs to this kDrive, for [link]. Blocks: call it off the main thread. */
    fun notebooks(tokenText: String, driveId: Long): List<Item> {
        val drive = KDrive(tokenText, driveId)
        return notebooksIn(drive, drive.privateSpace()?.id ?: "1")
    }

    /** The same on Google Drive, where the laptop keeps "Penultimate" at the top. */
    fun notebooks(client: GoogleClient, refreshToken: String): List<Item> = notebooksIn(GDrive(client, refreshToken), "root")

    private fun notebooksIn(drive: Drive, top: String): List<Item> {
        val home = drive.children(top).firstOrNull { it.dir && it.name == "Penultimate" }
            ?: throw DriveError("There's no Penultimate folder on this ${drive.label} yet. Turn on sync on your computer first.")
        return drive.children(home.id).filter { it.dir }.sortedBy { it.name.lowercase() }
    }

    /**
     * A sign-in through the browser, as the laptop does it. The page Google
     * ends on links back here. Await it off the main thread.
     */
    fun googleSignIn(client: GoogleClient) = GoogleSignIn(
        client, backLink = "intent:#Intent;package=${context.packageName};action=android.intent.action.MAIN;category=android.intent.category.LAUNCHER;end",
    )

    /**
     * The notebooks in a folder picked on the phone: the folder itself when it
     * holds one, else the folders in it that do. Blocks: call it off the main thread.
     */
    fun notebooks(tree: Uri): List<Item> {
        val folder = DeviceFolder(context, tree)
        val top = folder.children(folder.rootId)
        if (top.any { !it.dir && it.name == WORKSPACE }) return listOf(folder.item(folder.rootId, null))
        return top.filter { dir -> dir.dir && folder.children(dir.id).any { !it.dir && it.name == WORKSPACE } }
            .sortedBy { it.name.lowercase() }
    }

    /**
     * From now on, this phone's notebook is a copy of [folder] in the picked [tree], both ways.
     * The notebook open until now is kept, link and all, for [switchTo].
     */
    fun link(tree: Uri, folder: Item) {
        context.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        link(null, folder, FOLDER, "tree" to tree.toString(), label = folder.name)
    }

    /** From now on, this phone's notebook is a copy of [folder] on kDrive. */
    fun link(tokenText: String, driveId: Long, folder: Item) =
        link(tokenText, folder, "kdrive", "drive_id" to driveId.toString())

    /** The same on Google Drive. */
    fun link(client: GoogleClient, refreshToken: String, folder: Item) = link(
        JsonObject(mapOf("client_id" to JsonPrimitive(client.id), "client_secret" to JsonPrimitive(client.secret),
            "refresh_token" to JsonPrimitive(refreshToken))).toString(),
        folder, GDRIVE,
    )

    private fun link(secret: String?, folder: Item, provider: String, vararg more: Pair<String, String>, label: String = "Penultimate/${folder.name}") {
        val config = mapOf("provider" to provider, "folder_id" to folder.id, "folder_label" to label) + more
        switch {
            // Picked again: carry on from the copy kept here, with this sign-in.
            links.restore(Links.slotOf(config))
            if (secret != null) token.write(secret) else token.forget()
            val state = SyncState.load(stateFile)
            state.config = config
            state.save()
        }
    }

    /** Opens a notebook kept on the phone again, its link as it was left; the open one is kept in its place. */
    fun switchTo(slot: String) = switch { links.restore(slot) }

    /** Sets the open notebook aside with its link, then [open]s another: between rounds and edits, on the sync thread. */
    private fun switch(open: () -> Unit) = worker.execute {
        val failure = runCatching {
            links.park()
            open()
        }.exceptionOrNull()
        showOutside()
        main.post {
            loaded()
            if (failure != null) error = "Couldn't switch notebooks: ${failure.message ?: failure.javaClass.simpleName}"
            generation++
            SyncWorker.schedule(context, settings, linked = source != null, network = !onPhone)
            now()
        }
    }

    /** Removes a kept notebook from the phone, and its sign-in with it. */
    fun forget(slot: String) = worker.execute {
        links.list().firstOrNull { it.slot == slot }?.let { releaseFolder(it.config) }
        links.forget(slot)
        if (!token.exists() && !links.keptSignIn()) token.dropKey()
        main.post { loaded() }
    }

    /** Stop syncing and forget the token. The notebook stays on the phone. */
    fun unlink() {
        inUse?.retired = true
        // After the round that may be running, which would write the link back.
        worker.execute {
            releaseFolder(SyncState.load(stateFile).config)
            stateFile.delete()
            SyncState(stateFile).pageBases.deleteRecursively()
            token.forget()
            if (!links.keptSignIn()) runCatching { token.dropKey() }
            main.post { loaded() }
        }
        editPending = false
        source = null
        error = ""
        lastSync = 0.0
        SyncWorker.schedule(context, settings, linked = false)
    }

    /** Gives back the hold on a picked folder, if the link was one. Not on a switch: the kept link still needs it. */
    private fun releaseFolder(config: Map<String, String>) {
        if (config["provider"] != FOLDER) return
        val tree = Uri.parse(config["tree"] ?: return)
        runCatching { context.contentResolver.releasePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) }
    }

    /** The link is to a folder on the phone, not a cloud drive. */
    val onPhone get() = providerLabel == LABELS[FOLDER]

    companion object {
        private const val GDRIVE = "gdrive"
        private const val FOLDER = "folder"
        private const val WORKSPACE = "workspace.json"
        private val LABELS = mapOf("kdrive" to "kDrive", GDRIVE to "Google Drive", FOLDER to "this phone")
        private const val EDIT_DELAY_MS = 30_000L
        /** The longest writing without a pause holds an edit back, and how soon one whose round failed is tried again. */
        private const val EDIT_MAX_MS = 2 * 60_000L
        private const val SNAPSHOT_EVERY_MS = 15 * 60_000L
        /** Opening and closing: away for longer than this, coming back is opening. */
        private const val AWAY_MS = 2 * 60_000L
        @Volatile private var instance: Sync? = null

        fun get(context: Context, store: NotebookStore): Sync =
            instance ?: synchronized(this) { instance ?: Sync(context.applicationContext, store).also { instance = it } }
    }
}

/**
 * The drive's sign-in (a kDrive token, or Google's client and refresh token),
 * encrypted with a key that never leaves the phone's
 * keystore, so the file alone (in a backup, say) gives nothing away.
 */
internal class TokenBox(private val file: File, private val alias: String = "kdrive-token") {
    fun exists() = file.isFile

    fun read(): String? = try {
        val raw = Base64.decode(file.readText(), Base64.NO_WRAP)
        val cipher = Cipher.getInstance(TRANSFORM)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, IV))
        cipher.doFinal(raw, IV, raw.size - IV).decodeToString()
    } catch (e: Exception) {
        null
    }

    fun write(token: String) {
        val cipher = Cipher.getInstance(TRANSFORM)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val sealed = cipher.iv + cipher.doFinal(token.toByteArray())
        file.parentFile?.mkdirs()
        file.writeText(Base64.encodeToString(sealed, Base64.NO_WRAP))
    }

    fun forget() {
        file.delete()
    }

    /** Once no sign-in sealed with it is left anywhere, so a stray copy of one can't be opened. */
    fun dropKey() {
        KeyStore.getInstance(KEYSTORE).apply { load(null) }.deleteEntry(alias)
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (ks.getEntry(alias, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE).apply {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build())
        }.generateKey()
    }

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
        const val TRANSFORM = "AES/GCM/NoPadding"
        const val IV = 12
    }
}
