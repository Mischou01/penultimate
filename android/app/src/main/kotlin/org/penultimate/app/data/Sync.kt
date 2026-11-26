package org.penultimate.app.data

import android.content.Context
import android.net.ConnectivityManager
import android.os.Handler
import android.os.Looper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.penultimate.app.widget.Widgets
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
import java.util.concurrent.Executors
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keeps the phone's notebook level with the one the laptop syncs to kDrive or Google Drive,
 * both ways ([CloudSync]). When rounds run is a setting ([Settings.syncWhen]):
 * in the background (when the app comes forward, every few minutes while it
 * stays there, shortly after an edit made here, and from [SyncWorker] while
 * it is closed), on opening and closing the app (and after an edit), or only
 * by hand. A pull down on Home or "Sync now" always runs one.
 */
class Sync private constructor(private val context: Context, private val store: NotebookStore) {
    private val dir = File(context.filesDir, "sync")
    private val stateFile = File(dir, "state.json")
    private val token = TokenBox(File(dir, "token"))
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "sync").apply { isDaemon = true } }
    private val main = Handler(Looper.getMainLooper())
    private val settings = Settings.get(context)

    /** Where the notebook comes from ("Penultimate/Q13"), or null when not set up. */
    var source by mutableStateOf<String?>(null); private set
    /** "kDrive" or "Google Drive": what [source] is on. */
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

    init {
        val state = SyncState.load(stateFile)
        source = state.config["folder_label"]?.takeIf { state.config["folder_id"] != null && token.exists() }
        providerLabel = LABELS[state.config["provider"]] ?: "kDrive"
        lastSync = state.lastSync
        error = state.lastError
    }

    private var visible = false
    private val tick = object : Runnable {
        override fun run() {
            now(manual = false)
            main.postDelayed(this, INTERVAL_MS)
        }
    }

    /** The app is on screen: sync now and, in the background mode, every few minutes until [stop]. */
    fun start() {
        if (visible) return
        visible = true
        when (settings.syncWhen) {
            Settings.BACKGROUND -> main.post(tick)
            Settings.OPEN -> main.post { now(manual = false) }
        }
    }

    fun stop() {
        if (!visible) return
        visible = false
        main.removeCallbacks(tick)
        if (settings.syncWhen == Settings.OPEN) now(manual = false)
    }

    /** The sync settings changed: tick or not while on screen, and (un)schedule [SyncWorker]. */
    fun settingsChanged() {
        main.removeCallbacks(tick)
        if (visible && settings.syncWhen == Settings.BACKGROUND) main.postDelayed(tick, INTERVAL_MS)
        SyncWorker.schedule(context, settings, source != null)
    }

    /** Not now: by hand only, or Wi-Fi only on a metered network. */
    private fun held(manual: Boolean): Boolean {
        if (manual) return false
        if (settings.syncWhen == Settings.HAND) return true
        return settings.wifiOnly && context.getSystemService(ConnectivityManager::class.java).isActiveNetworkMetered
    }

    /**
     * Runs [work] (a write into the notebook) on the sync thread, between
     * rounds and never during one, then syncs a few seconds later: soon enough
     * for the laptop, late enough that a run of ticks goes out together.
     */
    fun edit(fromOutside: Boolean = false, work: () -> Unit) {
        worker.execute {
            runCatching(work)
            Widgets.refresh(context)
            // Made on the home screen: the app, if open, reads the agenda again.
            if (fromOutside) main.post { agendaVersion++ }
        }
        main.removeCallbacks(afterEdit)
        main.postDelayed(afterEdit, EDIT_DELAY_MS)
    }

    private val afterEdit = Runnable { now(manual = false) }

    /** A round now, unless [held]; [manual] is a pull down or "Sync now", which always runs. */
    fun now(manual: Boolean = true) {
        if (source == null || held(manual)) return
        if (running) {
            again = true // what changed meanwhile goes out right after
            return
        }
        running = true
        again = false
        worker.execute {
            val result = round()
            main.post {
                running = false
                progress = null
                show(result)
                if (again || result.deferred) now(manual = false)
            }
        }
    }

    /** One round for [SyncWorker], with the app closed or not; returns once it is done. */
    fun inBackground(): Boolean {
        if (source == null || held(manual = false)) return true
        val result = worker.submit<Round> { round() }.get()
        main.post { show(result) }
        return result.failure.isEmpty()
    }

    private class Round(val changed: Boolean, val failure: String, val deferred: Boolean, val lastSync: Double)

    /** On the sync thread. */
    private fun round(): Round {
        val state = SyncState.load(stateFile)
        var changed = false
        var deferred = false
        var failure = ""
        try {
            val folder = DriveFolder(openDrive(state.config), state.config.getValue("folder_id"))
            val onProgress = { done: Int, total: Int -> main.post { progress = done to total }; Unit }
            // A phone that just joined becomes a copy of the cloud first, so
            // whatever sat here before (a pushed test copy) never mixes in.
            val report = if (state.files.isEmpty()) Mirror.pull(store.folder, folder, state, onProgress)
                else CloudSync.syncOnce(store.folder, folder, state, onProgress)
            changed = report.downloaded + report.deletedHere + report.conflicts > 0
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
        if (changed) Widgets.refresh(context)
        return Round(changed, failure, deferred, state.lastSync)
    }

    private fun show(result: Round) {
        if (!running) progress = null
        error = result.failure
        if (result.failure.isEmpty()) lastSync = result.lastSync
        if (result.changed) generation++
    }

    /** The drive [config] names, signed in with what [token] keeps for it. */
    private fun openDrive(config: Map<String, String>): Drive {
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
            ?: throw DriveError("There's no Penultimate folder on this ${drive.label} yet. Turn on sync on the laptop first.")
        return drive.children(home.id).filter { it.dir }.sortedBy { it.name.lowercase() }
    }

    /**
     * A sign-in through the browser, as the laptop does it. The page Google
     * ends on links back here. Await it off the main thread.
     */
    fun googleSignIn(client: GoogleClient) = GoogleSignIn(
        client, backLink = "intent:#Intent;package=${context.packageName};action=android.intent.action.MAIN;category=android.intent.category.LAUNCHER;end",
    )

    /** From now on, this phone's notebook is a copy of [folder] on kDrive. */
    fun link(tokenText: String, driveId: Long, folder: Item) =
        link(tokenText, folder, "kdrive", "drive_id" to driveId.toString())

    /** The same on Google Drive. */
    fun link(client: GoogleClient, refreshToken: String, folder: Item) = link(
        JsonObject(mapOf("client_id" to JsonPrimitive(client.id), "client_secret" to JsonPrimitive(client.secret),
            "refresh_token" to JsonPrimitive(refreshToken))).toString(),
        folder, GDRIVE,
    )

    private fun link(secret: String, folder: Item, provider: String, vararg more: Pair<String, String>) {
        token.write(secret)
        val state = SyncState(stateFile)
        state.config = mapOf("provider" to provider, "folder_id" to folder.id, "folder_label" to "Penultimate/${folder.name}") + more
        state.save()
        source = state.config["folder_label"]
        providerLabel = LABELS.getValue(provider)
        error = ""
        lastSync = 0.0
        now()
        SyncWorker.schedule(context, settings, linked = true)
    }

    /** Stop syncing and forget the token. The notebook stays on the phone. */
    fun unlink() {
        token.forget()
        stateFile.delete()
        source = null
        error = ""
        lastSync = 0.0
        SyncWorker.schedule(context, settings, linked = false)
    }

    companion object {
        private const val GDRIVE = "gdrive"
        private val LABELS = mapOf("kdrive" to "kDrive", GDRIVE to "Google Drive")
        private const val INTERVAL_MS = 3 * 60_000L
        private const val EDIT_DELAY_MS = 4_000L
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
private class TokenBox(private val file: File) {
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
        KeyStore.getInstance(KEYSTORE).apply { load(null) }.deleteEntry(ALIAS)
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE).apply {
            init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build())
        }.generateKey()
    }

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
        const val ALIAS = "kdrive-token"
        const val TRANSFORM = "AES/GCM/NoPadding"
        const val IV = 12
    }
}
