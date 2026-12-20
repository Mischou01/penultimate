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
from ..core.sliding_pill import PillListWidget
from ..core.theme import Theme, build
from ..core.text_search import SearchHit

# Item-data roles for the result list.
_ROLE_HIT = Qt.ItemDataRole.UserRole  # the SearchHit itself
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
        self._theme = build(dark=True)

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme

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
        # One from a PDF says so too: it is not in the user's own words.
        mark = {"ink": "ink", "pdf": "PDF"}.get(index.data(_ROLE_KIND))
        if mark:
            # "≈ ink" for a row found by letting the recogniser be a little
            # wrong: the query is not on the page as typed, and a row that
            # doesn't say so reads as the search having lost its mind.
            if index.data(_ROLE_APPROX):
                mark = f"≈ {mark}"
            mark_w = fm_snip.horizontalAdvance(mark)
            painter.setFont(snip_font)
            painter.setPen(QColor(self._theme.faint))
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
            painter.setPen(QColor(self._theme.faint))
            painter.drawText(
                QRectF(right - badge_w, top, badge_w, fm_label.height()),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                badge,
            )
            right -= badge_w + 10.0

        label = index.data(_ROLE_LABEL) or ""
        painter.setFont(label_font)
        painter.setPen(QColor(self._theme.text))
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

        body = QColor(self._theme.text if selected else self._theme.faint)
        accent = QColor(self._theme.accent)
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
    activated = Signal(object)  # a SearchHit

    CARD_W = 520
    TINT_ALPHA = (208, 202)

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

        self.set_theme(build(dark=True))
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
        # More pages and PDFs are read while the panel is open: what that adds
        # must not take the selection off the row it is on.
        current = self._list.currentItem() if query == self._shown_query else None
        selected = current.data(_ROLE_HIT).page_uid if current is not None else None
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
            item.setData(_ROLE_HIT, hit)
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
            self._list.setCurrentRow(
                next((i for i, hit in enumerate(hits) if hit.page_uid == selected), 0)
            )
            self._list.sync_pill(animate=False)
        else:
            self._count.setText("No results")
            self._list.hide()
        self._resize_to_contents()

    def set_theme(self, theme: Theme) -> None:
        super().set_theme(theme)
        t = theme
        self._delegate.set_theme(t)
        self._list.set_pill_colors(t.pill_fill, t.pill_edge, t.hover_fill, t.hover_edge)
        r = css_radius
        self.setStyleSheet(f"""
            QWidget#searchPanel {{ background: transparent; }}
            QLineEdit#searchField {{
                background: {t.field};
                border: 1px solid {t.border};
                border-radius: {r(10)}px;
                padding: 0px 12px;
                color: {t.text};
                font-size: 14px;
                selection-background-color: {t.accent};
                selection-color: #fffaf6;
            }}
            QLineEdit#searchField:focus {{ border: 1px solid {t.accent}; }}
            QLabel#searchCount {{ color: {t.faint}; font-size: 12px; }}
            QToolButton#searchClose {{
                background: transparent; border: none; color: {t.faint};
                font-size: 14px; border-radius: {r(13)}px;
            }}
            QToolButton#searchClose:hover {{ color: {t.text}; background: {t.border}; }}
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
        self.activated.emit(item.data(_ROLE_HIT))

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
