package org.penultimate.app.page

import android.graphics.Matrix
import org.penultimate.format.html.QtHtml
import org.penultimate.format.html.QtHtmlWriter
import org.penultimate.format.html.RichText
import org.penultimate.format.html.TextEdit
import org.penultimate.format.json.Py
import org.penultimate.format.model.Arrange
import org.penultimate.format.model.Page
import org.penultimate.format.model.TextBox
import org.penultimate.render.text.QtFace
import org.penultimate.render.text.TextDrawable

/** Text boxes made or changed without typing in them. */
object TextBoxes {
    /** The font of a new box: what the page's latest one is in, else the desktop's own. */
    fun body(page: Page): RichText =
        (page.textBoxes.filter { "<body style=\" font-family" in it.html }.maxByOrNull { Py.toFloat(it.json["created_at"]) ?: 0.0 }?.let { QtHtml.parse(it.html) }
            ?: RichText(10.0, listOf("Adwaita Sans", "Penultimate Emoji"), emptyList())).copy(blocks = emptyList())

    /** An empty box whose first line is at scene point ([x], [y]), on [card] if one is there (`add_text_box`). */
    fun new(page: Page, x: Float, y: Float, card: Pair<String, Matrix>?, body: RichText): TextBox {
        val px = TextDrawable.pt(body.bodySizePt)
        val lift = (QtFace.SANS.ascent(px) + QtFace.SANS.descent(px)) / 2.0
        val now = System.currentTimeMillis() / 1000.0
        if (card != null) {
            val p = floatArrayOf(x, y).also(card.second::mapPoints)
            return TextBox.create(p[0].toDouble(), p[1] - lift, card.first, now)
        }
        val top = y - lift
        val fix = Arrange.correction(page, x.toDouble(), top, x + 220.0, top + 80.0)
        return TextBox.create(x + fix[0], top + fix[1], null, now)
    }

    /** [box] with the checkbox on line [line] ticked, or unticked. */
    fun ticked(box: TextBox, line: Int): TextBox {
        val edit = TextEdit(QtHtml.parse(box.html))
        if (!edit.tick(line)) return box
        return box.written(QtHtmlWriter.write(edit.rich), box.equations, System.currentTimeMillis() / 1000.0)
    }
}
