package org.penultimate.app.data

import org.penultimate.sync.SyncState
import java.io.File
import java.util.UUID

/**
 * Notebooks kept on the phone besides the open one, each with its link (sync
 * state and sign-in) if it had one, so switching back needs neither a new
 * sign-in (a kDrive token is shown only once) nor a fresh download.
 *
 * The open notebook is `notebook/` with its link in `sync/`; a kept one is that
 * pair moved whole into `links/<slot>/`. Moved, never copied: one file system,
 * so a switch is instant whatever the notebook's size, and the notebook and the
 * state describing it can't drift apart — a link's state restored over another
 * notebook would read every file of its own as deleted here.
 */
class Links(base: File) {
    private val notebook = File(base, "notebook")
    private val sync = File(base, "sync")
    private val kept = File(base, "links")

    class Kept(val slot: String, val config: Map<String, String>)

    fun list(): List<Kept> = kept.listFiles().orEmpty().filter { it.isDirectory }
        .map { Kept(it.name, SyncState.load(File(it, "sync/$STATE")).config) }

    /** Moves the open notebook and its link aside; with neither, there is nothing to keep. */
    fun park() {
        val config = SyncState.load(File(sync, STATE)).config
        if (!notebook.exists() && config.isEmpty()) return
        val slot = File(kept, if (config["folder_id"] != null) slotOf(config) else "kept-${System.currentTimeMillis()}")
        slot.mkdirs()
        move(notebook, File(slot, "notebook"))
        move(sync, File(slot, "sync"))
    }

    /** Opens the kept [slot] again, after [park]; false when there is no such slot. */
    fun restore(slot: String): Boolean {
        val from = File(kept, slot)
        if (!from.isDirectory) return false
        check(!notebook.exists() && !File(sync, STATE).exists()) { "Park the open notebook first" }
        sync.deleteRecursively() // all a stopped link leaves behind: no state, no sign-in
        move(File(from, "notebook"), notebook)
        move(File(from, "sync"), sync)
        from.deleteRecursively()
        return true
    }

    fun forget(slot: String) {
        File(kept, slot).deleteRecursively()
    }

    /** A kept link still holds a sign-in, sealed with the one keystore key. */
    fun keptSignIn(): Boolean = kept.listFiles().orEmpty().any { File(it, "sync/token").isFile }

    private fun move(from: File, to: File) {
        if (from.exists()) check(from.renameTo(to)) { "Couldn't move $from" }
    }

    companion object {
        private const val STATE = "state.json"

        /** The same notebook on the same drive (or picked folder) gets the same slot. */
        fun slotOf(config: Map<String, String>): String = UUID.nameUUIDFromBytes(
            listOf("provider", "drive_id", "tree", "folder_id").joinToString("\n") { config[it].orEmpty() }.toByteArray(),
        ).toString()
    }
}
