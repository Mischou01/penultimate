"""MainWindow's side of dictation.

The voice orb and its first-run model setup card, and where dictated text and
spoken commands land. Listening and transcribing are core/voice_capture.py and
core/speech.py. All of it is opt-in and stays unimported until switched on.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint

from ...core.preferences import set_pref


class VoiceMixin:
    def _toggle_voice_orb(self) -> None:
        if not self._voice_enabled:
            # The key is stood down with the feature, so this only guards the
            # roads that do not go through the shortcut.
            return
        if self._voice_orb is not None and self._voice_orb.is_open():
            # Not a plain close: if it is listening, the shortcut means "I am
            # done" rather than "throw that away". The × is the discard.
            self._voice_orb.finish_and_close()
            return
        self._show_canvas()
        if self._voice_orb is None:
            from ...ui.voice_orb import VoiceOrb

            self._voice_orb = VoiceOrb(self)
            self._voice_orb.hide()
            self._voice_orb.transcript_ready.connect(self._insert_dictated_text)
            self._voice_orb.command_recognized.connect(self._run_voice_command)
            self._voice_orb.setup_requested.connect(self._show_voice_setup)
            # The card is anchored to the orb and explains it, so it leaves
            # with it. Any download under way carries on regardless.
            self._voice_orb.closed.connect(self._hide_voice_setup)
        orb = self._voice_orb
        orb.set_theme(self._theme)
        orb.open_animated()
        self._position_voice_orb()
        orb.play_open()
        # Whether the model is downloaded is a filesystem-and-network question,
        # so it is asked on the worker and answered a moment later. Until then
        # the orb behaves normally; the card arrives if it turns out it cannot.
        from ...core import speech

        speech.check_ready(self._on_voice_ready)

    def _on_voice_ready(self, payload: object) -> None:
        from ...core import speech

        if not isinstance(payload, speech.Readiness):
            return
        orb = self._voice_orb
        if orb is None:
            return
        # Whichever is missing, the orb is a dead end until it is dealt with —
        # so both roads lead to the card rather than to a status line.
        self._voice_needs_install = not payload.installed
        orb.set_setup_required(not payload.ready)
        if not payload.ready and orb.is_open():
            self._show_voice_setup(int(payload.download_bytes or 0))

    def _voice_card(self, size: int = 0):
        card = self._voice_setup
        if card is None:
            from ...ui.voice_setup_card import VoiceSetupCard

            card = VoiceSetupCard(size, self)
            card.dismissed.connect(self._hide_voice_setup)
            card.ready.connect(self._on_voice_model_ready)
            card.download_progress.connect(self._refresh_activity)
            self._voice_setup = card
        else:
            card.set_size(size)
        return card

    def _show_voice_setup(self, size: int = 0) -> None:
        card = self._voice_card(size)
        card.set_needs_install(self._voice_needs_install)
        card.set_theme(self._theme)
        card.show()
        card.raise_()
        self._position_voice_setup()
        card.play_in()
        self._refresh_activity()

    def _hide_voice_setup(self) -> None:
        # Only the card goes away. A download already running is on the worker
        # and keeps going — "Hide" is not "cancel", and stopping a 670 MB fetch
        # halfway through because the explanation was in the way would be rude.
        if self._voice_setup is not None:
            self._voice_setup.hide()
            self._refresh_activity()

    def _on_voice_model_ready(self) -> None:
        self._hide_voice_setup()
        if self._voice_orb is not None:
            self._voice_orb.set_setup_required(False)

    def _position_voice_setup(self) -> None:
        """Sit the card above the orb, which is what it is talking about."""
        card = self._voice_setup
        orb = self._voice_orb
        if card is None or not card.isVisible() or orb is None:
            return
        card.adjustSize()
        size = card.card_geometry().size()
        card.move_card(
            orb.x() + (orb.width() - size.width()) // 2,
            max(12, orb.y() - size.height() - 12),
        )

    def _position_voice_orb(self) -> None:
        """Sit the orb at the bottom centre of the canvas.

        It is a child of the window rather than of the viewport — an animation
        running inside the viewport would drag the canvas into its repaints —
        so where the canvas ends has to be mapped over by hand.
        """
        orb = self._voice_orb
        if orb is None or not orb.isVisible():
            return
        home = orb.parentWidget()
        viewport = self._view.viewport()
        if home is None or viewport is None:
            return
        orb.move_to(
            viewport.mapTo(
                home,
                QPoint(
                    (viewport.width() - orb.width()) // 2,
                    viewport.height() - orb.height() - 8,
                ),
            )
        )

    def _insert_dictated_text(self, text: str) -> None:
        """Dictation lands at the caret, or in a new text box if there is none."""
        if not text:
            return
        from ...core.text_box_item import TextBoxItem

        item = self._scene.focusItem()
        if not isinstance(item, TextBoxItem):
            centre = self._view.mapToScene(self._view.viewport().rect().center())
            self._scene.add_text_box(centre)
            item = self._scene.focusItem()
            if not isinstance(item, TextBoxItem):
                return
        cursor = item.textCursor()
        cursor.insertText(text)
        item.setTextCursor(cursor)

    def _run_voice_command(self, action_id: str) -> None:
        """Run a spoken command through the shortcut it shares its id with.

        Deliberately no dispatch table of its own: the phrase list in
        ``voice_commands`` names shortcut ids, so anything the keyboard can do
        the voice does by the same code path, rebinding and all.
        """
        self._shortcuts.trigger(action_id)

    def _on_voice_assistant_toggled(self, enabled: bool) -> None:
        """Switch the assistant on or off, now rather than at the next launch.

        Switching it off has to take away what is already on screen: an orb
        left open would still be holding the microphone, and its setup card
        would still be offering to download a model for a feature that is no
        longer there.
        """
        self._voice_enabled = bool(enabled)
        set_pref("experimental_voice", self._voice_enabled)
        self._shortcuts.set_available("voice_orb", self._voice_enabled)
        if self._voice_enabled:
            return
        self._hide_voice_setup()
        if self._voice_orb is not None and self._voice_orb.is_open():
            self._voice_orb.close_animated()  # abandons the capture with it
