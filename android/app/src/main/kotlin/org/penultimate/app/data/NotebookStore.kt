package org.penultimate.app.data

import android.content.Context
import org.penultimate.format.io.Folder
import org.penultimate.format.io.Notebook
import org.penultimate.format.io.NotebookReader
import org.penultimate.format.model.Agenda
import java.io.File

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
}
