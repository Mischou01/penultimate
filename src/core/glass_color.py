"""A colour picker on the app's own glass card, in place of ``QColorDialog``.

The platform dialog was the one grey system window left in an app that is
otherwise one material. This is a :class:`~.glass_dialog.GlassDialog` with a
body of its own: a saturation and brightness field, a hue strip, a before and
after preview, a hex field, an eyedropper that samples the window behind the
card, and the colours picked here recently.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QImage,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from . import motion
from .glass_dialog import GlassDialog
from .preferences import get_pref, set_pref
from .theme import Theme, of

RECENT_MAX = 10
_TWEEN_MS = 200
_FIELD_H = 176
_KNOB = 9.0  # the handles' radius
_SWATCH = 22
# The loupe: this many screen pixels across, each drawn this large.
_LOUPE_PIXELS = 11
_LOUPE_CELL = 9


def recent_colors() -> list[str]:
    """The colours picked here, newest first."""
    return [c for c in str(get_pref("recent_colors")).split(",") if QColor(c).isValid()]


def _remember(color: QColor) -> None:
    name = color.name()
    kept = [c for c in recent_colors() if c != name]
    set_pref("recent_colors", ",".join([name, *kept][:RECENT_MAX]))


def _parse(text: str) -> QColor | None:
    """A typed colour: ``#a1b2c3``, ``a1b2c3``, ``#abc`` or a name like ``teal``."""
    text = text.strip()
    if not text:
        return None
    bare = text.lstrip("#")
    if len(bare) in (3, 6) and all(c in "0123456789abcdefABCDEF" for c in bare):
        text = "#" + bare
    color = QColor(text)
    return color if color.isValid() else None


def _ring(p: QPainter, centre: QPointF, fill: QColor) -> None:
    """A handle: the colour it sits on, in a white ring with a dark hairline.

    White and dark together read on any colour the field can show.
    """
    p.setBrush(fill)
    p.setPen(QPen(QColor(0, 0, 0, 90), 1.0))
    p.drawEllipse(centre, _KNOB + 1.5, _KNOB + 1.5)
    p.setPen(QPen(QColor(255, 255, 255), 2.5))
    p.drawEllipse(centre, _KNOB - 0.25, _KNOB - 0.25)


class ColorPicker(QWidget):
    """The picker's fields, as a :class:`GlassDialog` body.

    Holds hue, saturation and value rather than a QColor: a grey has no hue of
    its own, and dragging through one must not throw the hue strip back to red.
    """

    color_changed = Signal(QColor)

    def __init__(self, initial: QColor, theme: Theme, snapshot: QPixmap | None = None):
        super().__init__()
        self._theme = theme
        self._initial = QColor(initial) if initial.isValid() else QColor("#000000")
        self._snapshot = snapshot
        h, s, v = self._hsv_of(self._initial, 0.0)
        self._h, self._s, self._v = h, s, v
        self._tween = QVariantAnimation(self)
        self._tween.setStartValue(0.0)
        self._tween.setEndValue(1.0)
        motion.timed(self._tween, _TWEEN_MS)
        self._tween.valueChanged.connect(self._on_tween)
        self._tween_from = (h, s, v)
        self._tween_to = (h, s, v)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 4)
        layout.setSpacing(12)

        self.field = _Field(self)
        layout.addWidget(self.field)

        hue_row = QHBoxLayout()
        hue_row.setSpacing(10)
        self.dropper = _DropperButton(self)
        self.dropper.setVisible(snapshot is not None)
        self.dropper.clicked.connect(self._start_eyedropper)
        hue_row.addWidget(self.dropper)
        self.hue = _HueStrip(self)
        hue_row.addWidget(self.hue, 1)
        layout.addLayout(hue_row)

        value_row = QHBoxLayout()
        value_row.setSpacing(10)
        self.preview = _Preview(self)
        value_row.addWidget(self.preview)
        self.hex = QLineEdit(self)
        self.hex.setObjectName("dlgField")
        self.hex.setFixedWidth(104)
        self.hex.setMaxLength(24)  # a colour name, at most
        self.hex.setToolTip("A hex code like #3a7bd5, or a colour name")
        self.hex.textEdited.connect(self._on_hex_edited)
        self.hex.editingFinished.connect(self._sync_hex)
        value_row.addWidget(self.hex)
        self.rgb = QLabel(self)
        self.rgb.setObjectName("dlgDetail")
        value_row.addWidget(self.rgb, 1)
        layout.addLayout(value_row)

        self._recent_caption = QLabel("Recent", self)
        self._recent_caption.setObjectName("dlgCaption")
        layout.addWidget(self._recent_caption)
        recent_row = QHBoxLayout()
        recent_row.setSpacing(8)
        self.swatches: list[_Swatch] = []
        for name in recent_colors():
            swatch = _Swatch(QColor(name), theme, self)
            swatch.clicked.connect(lambda _c=False, n=name: self.set_color(QColor(n), animate=True))
            recent_row.addWidget(swatch)
            self.swatches.append(swatch)
        recent_row.addStretch(1)
        layout.addLayout(recent_row)
        self._recent_caption.setVisible(bool(self.swatches))

        self.setFocusProxy(self.hex)
        self._sync_hex()

    # ── the colour ───────────────────────────────────────────────────
    @staticmethod
    def _hsv_of(color: QColor, keep_hue: float) -> tuple[float, float, float]:
        h, s, v = color.hsvHueF(), color.hsvSaturationF(), color.valueF()
        return (keep_hue if h < 0 else h), s, v

    def color(self) -> QColor:
        return QColor.fromHsvF(min(self._h, 0.9999), self._s, self._v)

    def initial(self) -> QColor:
        return QColor(self._initial)

    def hsv(self) -> tuple[float, float, float]:
        return self._h, self._s, self._v

    def set_color(self, color: QColor, *, animate: bool = False, from_hex: bool = False) -> None:
        target = self._hsv_of(color, self._h)
        if not animate:
            self._tween.stop()
            self._apply(*target, from_hex=from_hex)
            return
        self._tween.stop()
        self._tween_from = (self._h, self._s, self._v)
        self._tween_to = target
        self._tween.start()

    def set_hue(self, h: float) -> None:
        self._tween.stop()
        self._apply(max(0.0, min(1.0, h)), self._s, self._v)

    def set_sv(self, s: float, v: float) -> None:
        self._tween.stop()
        self._apply(self._h, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))

    def _on_tween(self, t: float) -> None:
        (h0, s0, v0), (h1, s1, v1) = self._tween_from, self._tween_to
        dh = (h1 - h0 + 0.5) % 1.0 - 0.5  # round the short way
        self._apply((h0 + dh * t) % 1.0, s0 + (s1 - s0) * t, v0 + (v1 - v0) * t)

    def _apply(self, h: float, s: float, v: float, *, from_hex: bool = False) -> None:
        self._h, self._s, self._v = h, s, v
        color = self.color()
        if not from_hex:
            self._sync_hex()
        self.rgb.setText(f"RGB  {color.red()} · {color.green()} · {color.blue()}")
        self.field.update()
        self.hue.update()
        self.preview.update()
        self.color_changed.emit(color)

    def _on_hex_edited(self, text: str) -> None:
        color = _parse(text)
        if color is not None:
            self.set_color(color, from_hex=True)

    def _sync_hex(self) -> None:
        if self._tween.state() == QVariantAnimation.State.Running:
            target = QColor.fromHsvF(min(self._tween_to[0], 0.9999), *self._tween_to[1:])
        else:
            target = self.color()
        if self.hex.text() != target.name():
            self.hex.setText(target.name())
        self.rgb.setText(f"RGB  {target.red()} · {target.green()} · {target.blue()}")

    # ── the eyedropper ───────────────────────────────────────────────
    def _start_eyedropper(self) -> None:
        dialog = self.parentWidget()
        while dialog is not None and not isinstance(dialog, GlassDialog):
            dialog = dialog.parentWidget()
        if dialog is not None and self._snapshot is not None:
            _Eyedropper(dialog, self._snapshot, lambda c: self.set_color(c, animate=True))


class _Field(QWidget):
    """Saturation across, brightness down, for the current hue."""

    def __init__(self, picker: ColorPicker):
        super().__init__(picker)
        self._picker = picker
        self.setFixedHeight(_FIELD_H)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _inner(self) -> QRectF:
        return QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

    def _drag(self, pos: QPointF) -> None:
        r = self._inner()
        self._picker.set_sv(
            (pos.x() - r.left()) / max(1.0, r.width()),
            1.0 - (pos.y() - r.top()) / max(1.0, r.height()),
        )

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag(e.position())
            e.accept()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._drag(e.position())
            e.accept()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        h, s, v = self._picker.hsv()
        r = self._inner()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(r, 10.0, 10.0)
        p.save()
        p.setClipPath(path)
        p.fillRect(r, QColor.fromHsvF(min(h, 0.9999), 1.0, 1.0))
        white = QLinearGradient(r.topLeft(), r.topRight())
        white.setColorAt(0.0, QColor(255, 255, 255))
        white.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(r, white)
        black = QLinearGradient(r.topLeft(), r.bottomLeft())
        black.setColorAt(0.0, QColor(0, 0, 0, 0))
        black.setColorAt(1.0, QColor(0, 0, 0))
        p.fillRect(r, black)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._picker._theme.hover_edge, 1.0))
        p.drawPath(path)
        centre = QPointF(r.left() + s * r.width(), r.top() + (1.0 - v) * r.height())
        _ring(p, centre, self._picker.color())
        p.end()


class _HueStrip(QWidget):
    """The rainbow, with the hue's knob riding on it."""

    _TRACK = 12.0

    def __init__(self, picker: ColorPicker):
        super().__init__(picker)
        self._picker = picker
        self.setFixedHeight(int(2 * _KNOB + 6))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _track(self) -> QRectF:
        pad = _KNOB + 2
        mid = self.height() / 2
        return QRectF(pad, mid - self._TRACK / 2, self.width() - 2 * pad, self._TRACK)

    def _drag(self, x: float) -> None:
        t = self._track()
        self._picker.set_hue((x - t.left()) / max(1.0, t.width()))

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag(e.position().x())
            e.accept()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._drag(e.position().x())
            e.accept()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        h = self._picker.hsv()[0]
        t = self._track()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rainbow = QLinearGradient(t.topLeft(), t.topRight())
        for i in range(7):
            rainbow.setColorAt(i / 6, QColor.fromHsvF(min(i / 6, 0.9999), 1.0, 1.0))
        p.setPen(QPen(self._picker._theme.hover_edge, 1.0))
        p.setBrush(rainbow)
        p.drawRoundedRect(t, self._TRACK / 2, self._TRACK / 2)
        centre = QPointF(t.left() + h * t.width(), t.center().y())
        _ring(p, centre, QColor.fromHsvF(min(h, 0.9999), 1.0, 1.0))
        p.end()


class _Preview(QWidget):
    """Before and after, side by side. The before half takes you back to it."""

    def __init__(self, picker: ColorPicker):
        super().__init__(picker)
        self._picker = picker
        self.setFixedSize(68, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Left: the colour you started with. Click it to go back.")

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        if e.button() == Qt.MouseButton.LeftButton and e.position().x() < self.width() / 2:
            self._picker.set_color(self._picker.initial(), animate=True)
        e.accept()

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(r, 9.0, 9.0)
        p.save()
        p.setClipPath(path)
        half = r.width() / 2
        p.fillRect(QRectF(r.left(), r.top(), half, r.height()), self._picker.initial())
        p.fillRect(QRectF(r.left() + half, r.top(), r.width() - half, r.height()), self._picker.color())
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._picker._theme.hover_edge, 1.0))
        p.drawPath(path)
        p.end()


class _Swatch(QAbstractButton):
    """A recent colour: one press puts it back in the picker."""

    def __init__(self, color: QColor, theme: Theme, parent: QWidget):
        super().__init__(parent)
        self.color = QColor(color)
        self._theme = theme
        self.setFixedSize(_SWATCH + 4, _SWATCH + 4)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(color.name())

    def enterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        centre = QRectF(self.rect()).center()
        radius = _SWATCH / 2 + (1.5 if self.underMouse() else 0.0)
        p.setPen(QPen(self._theme.hover_edge, 1.0))
        p.setBrush(self.color)
        p.drawEllipse(centre, radius - 0.5, radius - 0.5)
        p.end()


class _DropperButton(QAbstractButton):
    """Pick a colour off the window behind the card."""

    def __init__(self, picker: ColorPicker):
        super().__init__(picker)
        self._picker = picker
        self.setFixedSize(QSize(30, 30))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Pick a colour from the window")

    def enterEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802 (Qt override)
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        theme = self._picker._theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(theme.hover_edge, 1.0))
        p.setBrush(theme.hover_fill if self.underMouse() else theme.chip_fill)
        p.drawRoundedRect(r, 9.0, 9.0)
        # A pipette, tip at the bottom left: a bulb, a collar, a tapering stem.
        ink = QColor(theme.text if self.underMouse() else theme.muted)
        p.translate(r.center())
        p.rotate(45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(-2.6, -9.0, 5.2, 5.6), 2.4, 2.4)  # bulb
        p.drawRoundedRect(QRectF(-4.2, -3.9, 8.4, 2.0), 1.0, 1.0)  # collar
        stem = QPainterPath()
        stem.moveTo(-1.9, -1.9)
        stem.lineTo(1.9, -1.9)
        stem.lineTo(0.9, 6.6)
        stem.lineTo(0.0, 8.8)
        stem.lineTo(-0.9, 6.6)
        stem.closeSubpath()
        p.drawPath(stem)
        p.end()


class _Eyedropper(QWidget):
    """The window as it was when the picker opened, with a loupe to pick from.

    Painted from a snapshot rather than by stepping out of the way: the card
    is modal, and the window behind it holds still while the eye goes looking.
    """

    def __init__(self, dialog: QWidget, snapshot: QPixmap, on_pick):
        super().__init__(dialog)
        self._snapshot = snapshot
        self._image: QImage = snapshot.toImage()
        self._dpr = snapshot.devicePixelRatio() or 1.0
        self._on_pick = on_pick
        self._pos: QPoint | None = None
        self.setGeometry(dialog.rect())
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        app = QApplication.instance()
        if app is not None:
            # After the dialog's own filter, so it runs first: Esc here backs out
            # of the eyedropper, not out of the whole picker.
            app.installEventFilter(self)
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        local = self.mapFromGlobal(QCursor.pos())
        if self.rect().contains(local):
            self._pos = local

    def sample(self, pos: QPoint) -> QColor:
        x = min(max(0, int(pos.x() * self._dpr)), self._image.width() - 1)
        y = min(max(0, int(pos.y() * self._dpr)), self._image.height() - 1)
        color = self._image.pixelColor(x, y)
        color.setAlpha(255)
        return color

    def _finish(self, color: QColor | None) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.hide()
        self.deleteLater()
        if color is not None:
            self._on_pick(color)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt override)
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self._finish(None)
            return True
        return False

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        old = self._loupe_rect()
        self._pos = e.position().toPoint()
        self.update(old.united(self._loupe_rect()).toAlignedRect().adjusted(-4, -4, 4, 4))

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        e.accept()
        if e.button() == Qt.MouseButton.LeftButton:
            self._finish(self.sample(e.position().toPoint()))
        else:
            self._finish(None)

    def _loupe_rect(self) -> QRectF:
        if self._pos is None:
            return QRectF()
        size = _LOUPE_PIXELS * _LOUPE_CELL
        x = self._pos.x() + 18
        y = self._pos.y() - size - 18
        if x + size > self.width() - 4:
            x = self._pos.x() - size - 18
        if y < 4:
            y = self._pos.y() + 18
        return QRectF(x, y, size, size + 26)  # the label hangs below

    def _paint_hint(self, p: QPainter) -> None:
        text = "Click to pick a colour · Esc to go back"
        font = QFont(self.font())
        font.setPixelSize(12)
        p.setFont(font)
        width = p.fontMetrics().horizontalAdvance(text) + 28
        pill = QRectF((self.width() - width) / 2, 14, width, 28)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 20, 200))
        p.drawRoundedRect(pill, 14, 14)
        p.setPen(QColor(255, 255, 255))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, _e) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.drawPixmap(0, 0, self._snapshot)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_hint(p)
        if self._pos is None:
            p.end()
            return
        area = self._loupe_rect()
        size = _LOUPE_PIXELS * _LOUPE_CELL
        lens = QRectF(area.left(), area.top(), size, size)
        circle = QPainterPath()
        circle.addEllipse(lens)

        half = _LOUPE_PIXELS // 2
        cx, cy = int(self._pos.x() * self._dpr), int(self._pos.y() * self._dpr)
        crop = self._image.copy(QRect(cx - half, cy - half, _LOUPE_PIXELS, _LOUPE_PIXELS))
        p.save()
        p.setClipPath(circle)
        p.fillRect(lens, QColor(0, 0, 0))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.drawImage(lens, crop)
        grid = QPen(QColor(0, 0, 0, 40), 1.0)
        p.setPen(grid)
        for i in range(1, _LOUPE_PIXELS):
            o = i * _LOUPE_CELL
            p.drawLine(QPointF(lens.left() + o, lens.top()), QPointF(lens.left() + o, lens.bottom()))
            p.drawLine(QPointF(lens.left(), lens.top() + o), QPointF(lens.right(), lens.top() + o))
        p.restore()

        centre = QRectF(
            lens.left() + half * _LOUPE_CELL, lens.top() + half * _LOUPE_CELL,
            _LOUPE_CELL, _LOUPE_CELL,
        )
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255), 2.0))
        p.drawRect(centre.adjusted(-1, -1, 1, 1))
        p.setPen(QPen(QColor(0, 0, 0, 160), 1.0))
        p.drawRect(centre.adjusted(-2, -2, 2, 2))
        p.setPen(QPen(QColor(255, 255, 255), 3.0))
        p.drawEllipse(lens)
        p.setPen(QPen(QColor(0, 0, 0, 90), 1.0))
        p.drawEllipse(lens.adjusted(-2, -2, 2, 2))

        color = self.sample(self._pos)
        label = color.name()
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        width = p.fontMetrics().horizontalAdvance(label) + 26
        pill = QRectF(lens.center().x() - width / 2, lens.bottom() + 6, width, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 20, 210))
        p.drawRoundedRect(pill, 10, 10)
        p.setBrush(color)
        p.setPen(QPen(QColor(255, 255, 255, 200), 1.0))
        p.drawEllipse(QPointF(pill.left() + 11, pill.center().y()), 4.5, 4.5)
        p.setPen(QColor(255, 255, 255))
        p.drawText(pill.adjusted(18, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        p.end()


def glass_color(
    parent: QWidget | None,
    initial: QColor | str,
    *,
    title: str = "Custom colour",
    remember: bool = True,
) -> QColor | None:
    """Pick a colour, starting from *initial*; ``None`` if backed out.

    What is picked joins the recent colours shown the next time, unless
    *remember* is off (setup writes nothing until its last button).
    """
    host = parent.window() if parent is not None else None
    if host is None or not host.isVisible():
        return None
    # Taken now, before the card is up, so the eyedropper sees the window
    # rather than the picker.
    snapshot = host.grab()
    picker = ColorPicker(QColor(initial), of(host), snapshot)
    answer = GlassDialog(
        host,
        title=title,
        body=picker,
        buttons=[("Cancel", False, "ghost"), ("Use colour", True, "primary")],
        cancel_value=False,
    ).exec()
    color = picker.color()
    picker.deleteLater()
    if not answer:
        return None
    if remember:
        _remember(color)
    return color
