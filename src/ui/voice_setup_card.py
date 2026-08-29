"""Dictation's words for the model setup card.

The faces, the bar and the "Hide is not cancel" rule all live in
:mod:`ui.model_setup_card`. This is what dictation says on them.
"""

from __future__ import annotations

from ..core import speech
from .model_setup_card import ModelOffer, ModelSetupCard, _ProgressLine, _megabytes

__all__ = [
    "INSTALL_COMMAND",
    "VoiceSetupCard",
    "_ProgressLine",
    "_megabytes",
]

# Run from the checkout, with the environment the app was installed into
# active. Both packages live in one extra, so one command covers either
# being missing — and it is the same line the README gives.
INSTALL_COMMAND = 'pip install -e ".[voice]"'


class VoiceSetupCard(ModelSetupCard):
    """Explains what dictation still needs, then does the part it can."""

    OFFER = ModelOffer(
        backend=speech,
        install_command=INSTALL_COMMAND,
        install_title="Dictation needs two packages",
        install_body=(
            "The speech recogniser and the microphone binding are not part of "
            "the base install. From the Penultimate folder, with its "
            "environment active, run:"
        ),
        offer_title="Set up dictation",
        offer_body=(
            "Speech is transcribed on this machine and never leaves it, so the "
            "model has to be downloaded once."
        ),
    )
