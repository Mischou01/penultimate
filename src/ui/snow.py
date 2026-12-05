"""A little snow for the turn of the year: the recap's scrim and its Start-page card.

The flakes live in widget coordinates; the owner calls :meth:`Snowfall.paint`
from its paintEvent and repaints what it likes. The clock only runs while
the widget is shown, the app is active and motion is on — with motion off the
flakes hold still where they are.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from PySide6.QtCore import QElapsedTimer, QObject, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..core import motion

_FRAME_MS = 33  # ambience, not interaction: 30 fps is plenty


@dataclass
class _Flake:
    x: float
    y: float
    r: float
    speed: float
    sway: float
    freq: float
    phase: float
    alpha: float
    crystal: bool
    angle: float
    spin: float


class Snowfall(QObject):
    """Flakes drifting down a rectangle of *per_10k* flakes per 10,000 px²."""

    frame = Signal()

    def __init__(
        self, owner: QWidget, per_10k: float, max_r: float = 3.2, pace: float = 1.0, seed: int | None = None
    ) -> None:
        super().__init__(owner)
        self._owner = owner
        self._per_10k = per_10k
        self._max_r = max_r
        self._pace = pace  # a short strip wants slower snow than a window
        self._rng = random.Random(seed)
        self._flakes: list[_Flake] = []
        self._w = self._h = 0.0
        self._t = 0.0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_MS)
        self._timer.timeout.connect(self._tick)
        owner.installEventFilter(self)
        QGuiApplication.instance().applicationStateChanged.connect(self._sync_clock)

    def resize(self, width: float, height: float) -> None:
        if (width, height) == (self._w, self._h):
            return
        old_w, old_h = self._w, self._h
        self._w, self._h = float(width), float(height)
        if old_w and old_h:
            # Keep the flakes where they were, in proportion, so a resize does not reshuffle the sky.
            for flake in self._flakes:
                flake.x *= width / old_w
                flake.y *= height / old_h
        want = round(width * height * self._per_10k / 10_000)
        while len(self._flakes) < want:
            self._flakes.append(self._new_flake(self._rng.uniform(0, max(height, 1.0))))
        del self._flakes[want:]

    def _new_flake(self, y: float) -> _Flake:
        rng = self._rng
        r = rng.uniform(1.0, self._max_r)
        depth = (r - 1.0) / max(self._max_r - 1.0, 0.1)  # bigger = nearer = faster and brighter
        return _Flake(
            x=rng.uniform(0, max(self._w, 1.0)),
            y=y,
            r=r,
            speed=(14.0 + 30.0 * depth + rng.uniform(-3.0, 3.0)) * self._pace,
            sway=rng.uniform(4.0, 14.0),
            freq=rng.uniform(0.25, 0.6),
            phase=rng.uniform(0, math.tau),
            alpha=0.35 + 0.55 * depth,
            crystal=r > self._max_r * 0.72 and rng.random() < 0.55,
            angle=rng.uniform(0, 60),
            spin=rng.uniform(-24.0, 24.0),
        )

    # ── clock ────────────────────────────────────────────────────────
    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt override)
        if watched is self._owner and event.type() in (event.Type.Show, event.Type.Hide):
            QTimer.singleShot(0, self, self._sync_clock)
        return False

    def _should_run(self) -> bool:
        app_active = QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        return self._owner.isVisible() and app_active and motion.factor() > 0.0

    def _sync_clock(self, *_args) -> None:
        if self._should_run():
            if not self._timer.isActive():
                self._clock.start()
                self._timer.start()
        else:
            self._timer.stop()

    def is_running(self) -> bool:
        return self._timer.isActive()

    def _tick(self) -> None:
        if not self._should_run():
            self._timer.stop()
            return
        dt = min(self._clock.restart() / 1000.0, 0.1) / motion.factor()
        self.step(dt)
        self.frame.emit()

    def step(self, dt: float) -> None:
        self._t += dt
        for flake in self._flakes:
            flake.y += flake.speed * dt
            flake.angle += flake.spin * dt
            if flake.y - flake.r * 3 > self._h:
                fresh = self._new_flake(-flake.r * 3)
                flake.__dict__.update(fresh.__dict__)

    # ── painting ─────────────────────────────────────────────────────
    def paint(self, p: QPainter, colour: QColor, strength: float = 1.0, rim: QColor | None = None) -> None:
        """*rim* outlines each flake, for white snow on a light ground."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for flake in self._flakes:
            x = flake.x + flake.sway * math.sin(self._t * flake.freq * math.tau + flake.phase)
            c = QColor(colour)
            c.setAlphaF(min(1.0, colour.alphaF() * flake.alpha * strength))
            if rim is not None:
                edge = QColor(rim)
                edge.setAlphaF(min(1.0, rim.alphaF() * flake.alpha * strength))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(edge)
                p.drawEllipse(QPointF(x, flake.y), flake.r + 0.8, flake.r + 0.8)
            if flake.crystal:
                pen = QPen(c, max(1.0, flake.r * 0.36))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                arm = flake.r * 1.9
                for k in range(3):
                    a = math.radians(flake.angle + 60 * k)
                    dx, dy = arm * math.cos(a), arm * math.sin(a)
                    p.drawLine(QPointF(x - dx, flake.y - dy), QPointF(x + dx, flake.y + dy))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(c)
                p.drawEllipse(QPointF(x, flake.y), flake.r, flake.r)
        p.restore()
