"""Floating Ctrl+F panel: search the whole notebook, jump to a page."""

from __future__ import annotations

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .overlay_panel import OverlayPanel
from ..core.glass_popup import css_radius
from ..core.sliding_pill import PillListWidget, hover_colors
from ..core.text_search import SearchHit

# Item-data roles for the result list.
# (section_uid, page_uid, text_box_uid, ink_rect) — ink_rect is None unless the
# match came from recognised handwriting, which has no text box to scroll to.
_ROLE_PAYLOAD = Qt.ItemDataRole.UserRole
_ROLE_LABEL = Qt.ItemDataRole.UserRole + 1
_ROLE_SNIPPET = Qt.ItemDataRole.UserRole + 2
_ROLE_MSTART = Qt.ItemDataRole.UserRole + 3
_ROLE_MLEN = Qt.ItemDataRole.UserRole + 4
_ROLE_COUNT = Qt.ItemDataRole.UserRole + 5
_ROLE_KIND = Qt.ItemDataRole.UserRole + 6
_ROLE_APPROX = Qt.ItemDataRole.UserRole + 7

_ROW_H = 56
_ROW_RADIUS = 10.0
_ROW_PAD_X = 14.0  # text inset from the row's left edge
_LINE_GAP = 4.0  # between the label line and the snippet line
_MAX_VISIBLE_ROWS = 6

# Fallbacks used until set_theme() supplies the live palette.
_DEFAULTS = {
    True: dict(bg="#262624", border="#3e3e38", field="#1f1f1d", text="#e8e5dc",
               muted="#9a978d", accent="#d97757", checked="#3a302b",
               checked_border="#d97757", hover="#383836"),
    False: dict(bg="#fdfcf8", border="#dad9d4", field="#ffffff", text="#3d3929",
                muted="#8a8678", accent="#c96442", checked="#f5ddd0",
                checked_border="#c96442", hover="#f1ede2"),
}

def _variant(base: QFont, scale: float, weight: QFont.Weight) -> QFont:
    """A resized/reweighted copy of *base* that survives point- or pixel-sized fonts."""
    font = QFont(base)
    if base.pointSizeF() > 0:
        font.setPointSizeF(base.pointSizeF() * scale)
    elif base.pixelSize() > 0:
        font.setPixelSize(max(1, round(base.pixelSize() * scale)))
    font.setWeight(weight)
    return font

class _ResultDelegate(QStyledItemDelegate):
    """Two-line rows: 'Section · Page' over a snippet with the match picked out.

    The selection lozenge is *not* drawn here — the list paints it underneath the
    rows so it can slide (see :class:`_ResultList`).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._c = _DEFAULTS[True]

    def set_colors(self, colors: dict) -> None:
        self._c = colors

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, _ROW_H)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(option.rect)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        label_font = _variant(option.font, 1.0, QFont.Weight.DemiBold)
        snip_font = _variant(option.font, 0.92, QFont.Weight.Normal)
        fm_label = QFontMetricsF(label_font)
        fm_snip = QFontMetricsF(snip_font)

        # Centre the two-line block in the row rather than hanging it off the top.
        block_h = fm_label.height() + _LINE_GAP + fm_snip.height()
        top = rect.top() + (rect.height() - block_h) / 2.0
        left = rect.left() + _ROW_PAD_X
        right = rect.right() - _ROW_PAD_X

        # A row whose match came from handwriting says so: the snippet is what
        # a model read, not what anybody typed, and a word it got slightly
        # wrong is a lot less baffling when the row admits where it came from.
        if index.data(_ROLE_KIND) == "ink":
            # "≈ ink" for a row found by letting the recogniser be a little
            # wrong: the query is not on the page as typed, and a row that
            # doesn't say so reads as the search having lost its mind.
            mark = "≈ ink" if index.data(_ROLE_APPROX) else "ink"
            mark_w = fm_snip.horizontalAdvance(mark)
            painter.setFont(snip_font)
            painter.setPen(QColor(self._c["muted"]))
            painter.drawText(
                QRectF(right - mark_w, top, mark_w, fm_label.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                mark,
            )
            right -= mark_w + 10.0

        # "×3" sits at the far right of the label line, out of the label's way.
        count = int(index.data(_ROLE_COUNT) or 0)
        if count > 1:
            badge = f"×{count}"
            badge_w = fm_snip.horizontalAdvance(badge)
            painter.setFont(snip_font)
            painter.setPen(QColor(self._c["muted"]))
            painter.drawText(
                QRectF(right - badge_w, top, badge_w, fm_label.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                badge,
            )
            right -= badge_w + 10.0

        label = index.data(_ROLE_LABEL) or ""
        painter.setFont(label_font)
        painter.setPen(QColor(self._c["text"]))
        painter.drawText(
            QRectF(left, top, max(0.0, right - left), fm_label.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            fm_label.elidedText(label, Qt.TextElideMode.ElideRight, right - left),
        )

        snippet = index.data(_ROLE_SNIPPET) or ""
        m_start = int(index.data(_ROLE_MSTART) or 0)
        m_len = int(index.data(_ROLE_MLEN) or 0)
        if m_len > 0 and 0 <= m_start <= len(snippet):
            head, match, tail = (
                snippet[:m_start],
                snippet[m_start:m_start + m_len],
                snippet[m_start + m_len:],
            )
        else:
            head, match, tail = snippet, "", ""

        body = QColor(self._c["text"] if selected else self._c["muted"])
        accent = QColor(self._c["accent"])
        bold = _variant(snip_font, 1.0, QFont.Weight.Bold)
        snip_top = top + fm_label.height() + _LINE_GAP
        baseline = snip_top + fm_snip.ascent()

        # Lay the three runs out by hand: the tail is the only part that can
        # overrun, so eliding as we go keeps the match itself always visible.
        x = left
        avail = rect.right() - _ROW_PAD_X - left
        for text, font, color in ((head, snip_font, body), (match, bold, accent),
                                  (tail, snip_font, body)):
            if not text or avail <= 0:
                continue
            metrics = QFontMetricsF(font)
            if metrics.horizontalAdvance(text) > avail:
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, avail)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QPoint(round(x), round(baseline)), text)
            width = metrics.horizontalAdvance(text)
            x += width
            avail -= width

        painter.restore()

class _ResultList(PillListWidget):
    """Search results, wearing the shared sliding-lozenge selection."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent, radius=_ROW_RADIUS)
        self.setObjectName("searchList")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # keep focus in the field

class NotebookSearchPanel(OverlayPanel):
    """A frosted, floating find panel. The host owns the actual searching:
    it listens for ``query_changed`` and feeds results back via ``set_results``.

    The widget is larger than the glass card it draws: :attr:`PAD` of slack all
    round is where the painted shadow falls. Callers should therefore position
    it with :meth:`move_card` and snapshot :meth:`card_geometry` for the
    backdrop, never the raw widget geometry.
    """

    query_changed = Signal(str)
    # section_uid, page_uid, text_box_uid
    activated = Signal(str, str, str, object)

    CARD_W = 520

    FOCUS_ON_OPEN = False

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("searchPanel")
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

        inset = self.PAD + 12
        outer = QVBoxLayout(self)
        outer.setContentsMargins(inset, inset, inset, inset)
        outer.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(10)
        self._field = QLineEdit(self)
        self._field.setObjectName("searchField")
        self._field.setPlaceholderText("Search notebook…")
        self._field.setFixedHeight(36)
        self._field.installEventFilter(self)
        self._field.textChanged.connect(self._on_text_changed)
        row.addWidget(self._field, 1)

        self._count = QLabel("", self)
        self._count.setObjectName("searchCount")
        self._count.setAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        )
        row.addWidget(self._count, 0)

        self._close_btn = QToolButton(self)
        self._close_btn.setObjectName("searchClose")
        self._close_btn.setText("✕")
        self._close_btn.setFixedSize(26, 26)
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self._request_close)
        row.addWidget(self._close_btn, 0)
        outer.addLayout(row)

        self._list = _ResultList(self)
        self._delegate = _ResultDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        self._list.itemClicked.connect(lambda _i: self._activate_current())
        outer.addWidget(self._list)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(130)
        self._debounce.timeout.connect(self._emit_query)

        # What the list is currently showing, so a repeated query is a no-op.
        self._shown_query: str | None = None
        self._shown_hits: list[SearchHit] = []

        self.set_theme(True, {})
        self._list.hide()

    # ── public API ───────────────────────────────────────────────────
    def query(self) -> str:
        return self._field.text().strip()

    def focus_input(self) -> None:
        self._field.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._field.selectAll()

    def set_results(self, hits: list[SearchHit]) -> None:
        # The debounce can re-fire a query the list is already showing (opening
        # searches immediately, then the timer repeats it). Rebuilding would
        # snap the selection back to the first row under a user who has already
        # arrowed down, so only rebuild when the results actually changed.
        query = self.query()
        if query == self._shown_query and hits == self._shown_hits:
            return
        self._shown_query, self._shown_hits = query, list(hits)

        self._list.drop_pill()
        self._list.clear()
        if not query:
            self._count.setText("")
            self._list.hide()
            self._resize_to_contents()
            return

        for hit in hits:
            item = QListWidgetItem()
            item.setData(
                _ROLE_PAYLOAD,
                (hit.section_uid, hit.page_uid, hit.text_box_uid, hit.ink_rect),
            )
            item.setData(_ROLE_KIND, hit.kind)
            item.setData(_ROLE_APPROX, hit.approximate)
            item.setData(_ROLE_LABEL, f"{hit.section_title}  ·  {hit.page_title}")
            item.setData(_ROLE_SNIPPET, hit.snippet)
            item.setData(_ROLE_MSTART, hit.snippet_match_start)
            item.setData(_ROLE_MLEN, hit.snippet_match_len)
            item.setData(_ROLE_COUNT, hit.match_count)
            self._list.addItem(item)

        if hits:
            self._count.setText(f"{len(hits)} page{'s' if len(hits) != 1 else ''}")
            self._list.show()
            self._list.setCurrentRow(0)
            self._list.sync_pill(animate=False)
        else:
            self._count.setText("No results")
            self._list.hide()
        self._resize_to_contents()

    def set_theme(self, dark: bool, palette: dict) -> None:
        self._dark = dark
        d = _DEFAULTS[dark]

        def p(key, fallback):
            value = palette.get(key) if palette else None
            return value or fallback

        c = dict(
            bg=p("settings_bg", d["bg"]),
            border=p("group_border", d["border"]),
            field=p("combo_popup_bg", d["field"]),
            text=p("text", d["text"]),
            muted=d["muted"],
            accent=p("checked_border", d["accent"]),
        )
        self._colors = c
        self._delegate.set_colors(c)

        # A glass lozenge, not a solid block: the frosted backdrop reads through it.
        fill = QColor(p("checked", d["checked"]))
        fill.setAlpha(165 if dark else 150)
        hover_fill, hover_edge = hover_colors(dark)
        self._list.set_pill_colors(
            fill, QColor(255, 255, 255, 70 if dark else 130), hover_fill, hover_edge
        )

        # Translucent tint over the blurred backdrop — frosted but legible.
        self._tint = QColor(c["bg"])
        self._tint.setAlpha(208 if dark else 202)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#searchPanel {{ background: transparent; }}
            QLineEdit#searchField {{
                background: {c['field']};
                border: 1px solid {c['border']};
                border-radius: {r(10)}px;
                padding: 0px 12px;
                color: {c['text']};
                font-size: 14px;
                selection-background-color: {c['accent']};
                selection-color: #fffaf6;
            }}
            QLineEdit#searchField:focus {{ border: 1px solid {c['accent']}; }}
            QLabel#searchCount {{ color: {c['muted']}; font-size: 12px; }}
            QToolButton#searchClose {{
                background: transparent; border: none; color: {c['muted']};
                font-size: 14px; border-radius: {r(13)}px;
            }}
            QToolButton#searchClose:hover {{ color: {c['text']}; background: {c['border']}; }}
            QListWidget#searchList {{
                background: transparent; border: none; outline: none;
            }}
            QListWidget#searchList::item {{ border: none; background: transparent; }}
        """)

    # ── internals ────────────────────────────────────────────────────
    def _resize_to_contents(self) -> None:
        rows = self._list.count()
        # isHidden(), not isVisible(): the latter is False until the whole panel
        # is on screen, which would leave the list at its default height.
        if rows and not self._list.isHidden():
            self._list.setFixedHeight(min(rows, _MAX_VISIBLE_ROWS) * _ROW_H + 6)
        self.adjustSize()
        self.setFixedWidth(self.CARD_W + 2 * self.PAD)

    def _on_text_changed(self, _text: str) -> None:
        self._debounce.start()

    def _emit_query(self) -> None:
        self.query_changed.emit(self.query())

    def _move_selection(self, delta: int) -> None:
        count = self._list.count()
        if count == 0:
            return
        row = self._list.currentRow()
        # Wrap: with a sliding pill, running off the end reads as a long glide back.
        self._list.setCurrentRow((row + delta) % count if row >= 0 else 0)

    def _activate_current(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        section_uid, page_uid, text_box_uid, ink_rect = item.data(_ROLE_PAYLOAD)
        self.activated.emit(section_uid, page_uid, text_box_uid, ink_rect)

    def _request_close(self) -> None:
        self.close_animated()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                self._move_selection(1)
                return True
            if key == Qt.Key.Key_Up:
                self._move_selection(-1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate_current()
                return True
            if key == Qt.Key.Key_Escape:
                self._request_close()
                return True
        return super().eventFilter(obj, event)
