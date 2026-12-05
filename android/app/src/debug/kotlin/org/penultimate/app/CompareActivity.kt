package org.penultimate.app

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.RectF
import android.os.Bundle
import android.view.WindowManager
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import org.penultimate.app.data.NotebookStore
import org.penultimate.render.PageThumbnail
import org.penultimate.render.Palette
import org.penultimate.render.math.LBox
import org.penultimate.render.math.MFont
import org.penultimate.render.math.MathText
import org.penultimate.render.text.Fonts
import org.penultimate.render.text.TextDrawable
import java.io.File

/**
 * Debug builds only. Draws the parts of pages that `files/compare/pages.json`
 * names (written by android/tools/compare/desktop_pages.py) into
 * `files/compare/phone/`, with every text box's lines in `phone/lines.json`,
 * then writes `files/compare/done`.
 */
class CompareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        intent.getStringExtra("box")?.let { box ->
            // One text box's lines and measures, into the cache: `cat` it with run-as.
            boxDump(box)
            finish()
            return
        }
        intent.getStringExtra("math")?.let { box ->
            // One text box's formulas as laid out here, into the cache: `cat` it with run-as.
            mathTrees(box)
            finish()
            return
        }
        intent.getStringExtra("pdf")?.let { name ->
            // A PDF page's characters as the highlighter reads them (path under the app's data dir): cache/pdf_probe.json.
            pdfProbe(File(filesDir.parentFile, name), intent.getIntExtra("page", 0))
            finish()
            return
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        TextDrawable.RECORD = true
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
                val lines = JSONObject()
                val advances = JSONObject()
                for ((n, uid) in uids.withIndex()) {
                    val ref = refs[uid] ?: continue
                    val entry = pages.getJSONObject(uid)
                    val r = entry.getJSONArray("rect")
                    val x = r.getDouble(0).toFloat()
                    val y = r.getDouble(1).toFloat()
                    val area = RectF(x, y, x + r.getDouble(2).toFloat(), y + r.getDouble(3).toFloat())
                    val width = entry.getJSONArray("size").getInt(0)
                    val height = entry.getJSONArray("size").getInt(1)
                    say("${n + 1}/${uids.size} ${entry.optString("title")}")
                    val page = ref.load()
                    lines.put(uid, JSONObject().apply {
                        for (tb in page.textBoxes) {
                            val drawable = TextDrawable(tb, fonts)
                            put(tb.uid, JSONArray().apply {
                                for (l in drawable.lines()) put(JSONArray().put(l.y?.toDouble() ?: JSONObject.NULL).put(l.height.toDouble()).put(l.text))
                            })
                            advances.put(tb.uid, JSONArray().apply {
                                for (m in drawable.measures()) put(JSONArray().put(m.text).put(JSONArray(m.advance.toList())).put(JSONArray(m.overhang.toList())))
                            })
                        }
                    })
                    for (dark in listOf(false, true)) {
                        // The desktop's size, the area fitted into it as Qt fits it.
                        val bitmap = PageThumbnail.draw(page, store.folder, fonts, if (dark) Palette.DARK else Palette.LIGHT, width, 0, height) { area }
                        File(out, "$uid-${if (dark) "d" else "l"}.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
                        bitmap.recycle()
                    }
                }
                File(out, "lines.json").writeText(lines.toString())
                File(out, "advances.json").writeText(advances.toString())
                File(dir, "done").writeText("ok\n")
                say("done: ${uids.size} pages")
            } catch (e: Exception) {
                File(dir, "done").writeText("failed: $e\n")
                say("failed: $e")
            }
        }.start()
    }

    private fun boxDump(prefix: String) {
        TextDrawable.RECORD = true
        val fonts = Fonts(assets)
        val out = JSONObject()
        for (ref in NotebookStore(applicationContext).read().sections.flatMap { it.pages }) {
            val tb = ref.load().textBoxes.firstOrNull { it.uid.startsWith(prefix) } ?: continue
            val drawable = TextDrawable(tb, fonts)
            out.put("lines", JSONArray().apply { for (l in drawable.lines()) put(JSONArray().put(l.y?.toDouble() ?: JSONObject.NULL).put(l.text)) })
            out.put("measures", JSONArray().apply {
                for (m in drawable.measures()) put(JSONArray().put(m.text).put(JSONArray(m.advance.toList())).put(JSONArray(m.overhang.toList())))
            })
        }
        File(cacheDir, "box.json").writeText(out.toString())
    }

    private fun mathTrees(boxUid: String) {
        val store = NotebookStore(applicationContext)
        val fonts = Fonts(assets)
        val out = JSONObject()
        for (ref in store.read().sections.flatMap { it.pages }) {
            val tb = ref.load().textBoxes.firstOrNull { it.uid == boxUid } ?: continue
            for ((id, tree) in tb.equations) out.put(id, tree(MathText(tree, MFont(TextDrawable.em(10.0)), fonts).root))
        }
        File(cacheDir, "math.json").writeText(out.toString())
    }

    private fun tree(box: LBox): JSONObject = JSONObject().apply {
        put("w", box.width.toDouble()); put("a", box.ascent.toDouble()); put("d", box.descent.toDouble())
        box.glyph?.let { put("g", "${it.second}@${it.first.px}") }
        if (box.kids.isNotEmpty()) put("kids", JSONArray().apply {
            for (k in box.kids) put(JSONArray().put(k.dx.toDouble()).put(k.dy.toDouble()).put(tree(k.box)))
        })
    }

    private fun pdfProbe(file: File, index: Int) {
        val loader = org.penultimate.render.media.MediaLoader()
        val out = JSONObject()
        val done = java.util.concurrent.CountDownLatch(1)
        loader.submit {
            runCatching {
                val t0 = System.nanoTime()
                val text = loader.pdfText(file, index)
                out.put("ms", (System.nanoTime() - t0) / 1_000_000)
                if (text != null) {
                    out.put("count", text.count).put("size", "${text.width}x${text.height}").put("text", text.text)
                    out.put("boxes", JSONArray().apply { for (i in 0 until minOf(text.count, 40)) put(JSONArray(text.box(i).map { it.toDouble() })) })
                    out.put("lines 0-end", JSONArray().apply { text.highlightRects(0, text.count - 1).forEach { put(JSONArray(it.toList())) } })
                }
            }.onFailure { out.put("error", it.toString()) }
            done.countDown()
        }
        done.await(20, java.util.concurrent.TimeUnit.SECONDS)
        loader.close()
        File(cacheDir, "pdf_probe.json").writeText(out.toString(1))
    }
}
