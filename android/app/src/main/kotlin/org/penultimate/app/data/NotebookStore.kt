package org.penultimate.app.data

import android.content.Context
import org.penultimate.format.io.Folder
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.model.Agenda
import org.penultimate.format.model.Calendars
import java.io.File
import java.time.LocalDate

/**
 * Where the notebook lives on the phone: the app's private storage, so no
 * permission at all. [Sync] fills it from kDrive; a debug build can also get
 * one copied in with `android/tools/push_notebook.sh <notebook>`.
 */
class NotebookStore(context: Context) {
    val folder: File = File(context.filesDir, "notebook")

    fun exists(): Boolean = File(folder, Folder.WORKSPACE).isFile

    fun read(): Notebook = NotebookReader.read(folder)

    fun agenda(): Agenda = Agenda.read(Folder.readObject(File(folder, Folder.AGENDA)))

    /** Which other calendars the notebook shows (`calendars.json`). */
    fun calendars(): Calendars = Calendars.parse(File(folder, Folder.CALENDARS).takeIf { it.isFile }?.readText())

    /** Applies [edit] to the list as it is on disk now and writes it; on [Sync]'s thread, as [editAgenda]. */
    fun editCalendars(edit: (Calendars) -> Calendars): Calendars =
        edit(calendars()).also { Folder.writeAtomic(File(folder, Folder.CALENDARS), it.text()) }

    /**
     * Applies [edit] to the agenda as it is on disk now and writes the result,
     * which it returns. Run it on [Sync]'s thread ([Sync.edit]), so a round
     * never lands a copy between the read and the write. A file there but
     * unreadable is left alone (null), rather than saved over with an empty list.
     */
    fun editAgenda(edit: (Agenda) -> Agenda): Agenda? {
        val file = File(folder, Folder.AGENDA)
        val current = if (file.exists()) Folder.readObject(file)?.let(Agenda::parse) ?: return null else Agenda.read(null)
        return edit(current).also { Folder.writeAtomic(file, it.text(LocalDate.now())) }
    }
}
