"""Running a Studio request off the GUI thread.

A QRunnable on the global pool, like the update check: the client blocks on the
network, and a stream can run for a minute. Deltas cross back as queued
signals; the panel coalesces them into one repaint per frame.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from . import client
from .client import AIError, Message
from .providers import ModelInfo, Provider


class _Signals(QObject):
    delta = Signal(str)
    thinking = Signal()
    usage = Signal(int, int)
    done = Signal()
    failed = Signal(str)
    models = Signal(str, object)  # provider id, list[ModelInfo] | str (an error)


class _StreamTask(QRunnable):
    def __init__(self, signals, provider, model, messages, max_tokens, cancel) -> None:
        super().__init__()
        self._s = signals
        self._args = (provider, model, messages)
        self._max_tokens = max_tokens
        self._cancel = cancel

    def run(self) -> None:
        try:
            for delta in client.stream(
                *self._args, max_tokens=self._max_tokens, cancel=self._cancel
            ):
                if self._cancel.is_set():
                    return
                if delta.text:
                    self._s.delta.emit(delta.text)
                elif delta.thinking:
                    self._s.thinking.emit()
                if delta.usage is not None:
                    self._s.usage.emit(delta.usage.input_tokens, delta.usage.output_tokens)
        except AIError as exc:
            if not self._cancel.is_set():
                self._s.failed.emit(str(exc))
            return
        except Exception as exc:  # a thread must never take the app down
            if not self._cancel.is_set():
                self._s.failed.emit(f"Something went wrong: {type(exc).__name__}")
            return
        if not self._cancel.is_set():
            self._s.done.emit()


class _ModelsTask(QRunnable):
    def __init__(self, signals, provider) -> None:
        super().__init__()
        self._s = signals
        self._provider = provider

    def run(self) -> None:
        try:
            result: object = client.list_models(self._provider)
        except AIError as exc:
            result = str(exc)
        except Exception as exc:
            result = f"Could not list models: {type(exc).__name__}"
        self._s.models.emit(self._provider.id, result)


class StudioRequest(QObject):
    """One streamed answer. Connect to the signals, then ``start()``."""

    delta = Signal(str)
    thinking = Signal()
    usage = Signal(int, int)
    done = Signal()
    failed = Signal(str)

    def __init__(
        self,
        provider: Provider,
        model: str,
        messages: list[Message],
        *,
        max_tokens: int = 4096,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._cancel = threading.Event()
        # Unparented: the task holds it too, so a panel that drops this request
        # mid-stream cannot leave the worker emitting on a deleted object.
        self._signals = _Signals()
        for name in ("delta", "thinking", "usage", "done", "failed"):
            getattr(self._signals, name).connect(getattr(self, name))
        self._task = _StreamTask(self._signals, provider, model, messages, max_tokens, self._cancel)

    def start(self) -> None:
        QThreadPool.globalInstance().start(self._task)

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()


class ModelLister(QObject):
    """Model lists per provider, fetched once a session and kept."""

    listed = Signal(str, object)  # provider id, list[ModelInfo] | str

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._signals = _Signals()
        self._signals.models.connect(self._on_models)
        self._cache: dict[str, list[ModelInfo]] = {}
        self._pending: set[str] = set()

    def cached(self, provider_id: str) -> list[ModelInfo] | None:
        return self._cache.get(provider_id)

    def info(self, provider_id: str, model_id: str) -> ModelInfo | None:
        return next((m for m in self._cache.get(provider_id) or () if m.id == model_id), None)

    def fetch(self, provider: Provider, *, force: bool = False) -> None:
        if provider.id in self._pending or (not force and provider.id in self._cache):
            if provider.id in self._cache:
                self.listed.emit(provider.id, self._cache[provider.id])
            return
        self._pending.add(provider.id)
        QThreadPool.globalInstance().start(_ModelsTask(self._signals, provider))

    def forget(self, provider_id: str) -> None:
        self._cache.pop(provider_id, None)

    def _on_models(self, provider_id: str, result: object) -> None:
        self._pending.discard(provider_id)
        if isinstance(result, list):
            self._cache[provider_id] = result
        self.listed.emit(provider_id, result)
