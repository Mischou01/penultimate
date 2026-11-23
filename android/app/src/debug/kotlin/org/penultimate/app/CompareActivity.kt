package org.penultimate.app

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.RectF
import android.os.Bundle
import android.view.WindowManager
import android.widget.TextView
import org.json.JSONObject
import org.penultimate.app.data.NotebookStore
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.text.Fonts
import java.io.File

/**
 * Debug builds only. Draws the parts of pages that `files/compare/pages.json`
 * names (written by android/tools/compare/desktop_pages.py) into
 * `files/compare/phone/`, then writes `files/compare/done`.
 */
class CompareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val status = TextView(this).apply { textSize = 18f; setPadding(48, 200, 48, 48) }
        setContentView(status)
        fun say(text: String) = runOnUiThread { status.text = text }
        Thread {
            val dir = File(filesDir, "compare")
            File(dir, "done").delete()
            try {
                val spec = JSONObject(File(dir, "pages.json").readText())
                val pages = spec.getJSONObject("pages")
                val store = NotebookStore(applicationContext)
                val refs = store.read().sections.flatMap { it.pages }.associateBy { it.uid }
                val fonts = Fonts(assets)
                val out = File(dir, "phone").apply { deleteRecursively(); mkdirs() }
                val uids = pages.keys().asSequence().toList()
                for ((n, uid) in uids.withIndex()) {
                    val ref = refs[uid] ?: continue
                    val entry = pages.getJSONObject(uid)
                    val r = entry.getJSONArray("rect")
                    val x = r.getDouble(0).toFloat()
                    val y = r.getDouble(1).toFloat()
                    val area = RectF(x, y, x + r.getDouble(2).toFloat(), y + r.getDouble(3).toFloat())
                    val width = entry.getJSONArray("size").getInt(0)
                    say("${n + 1}/${uids.size} ${entry.optString("title")}")
                    val page = ref.load()
                    for (dark in listOf(false, true)) {
                        val bitmap = PageThumbnail.draw(page, store.folder, fonts, if (dark) Palette.DARK else Palette.LIGHT, width, 0) { area }
                        File(out, "$uid-${if (dark) "d" else "l"}.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
                        bitmap.recycle()
                    }
                }
                File(dir, "done").writeText("ok\n")
                say("done: ${uids.size} pages")
            } catch (e: Exception) {
                File(dir, "done").writeText("failed: $e\n")
                say("failed: $e")
            }
        }.start()
    }
}
