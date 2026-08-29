"""Handwriting search's words for the model setup card.

Same card as dictation's, different sentences — see
:mod:`ui.model_setup_card`. The one thing worth saying differently is what the
model is *for*: it reads the ink so Ctrl+F can find it, and it never writes
anything back onto the page. People are reasonably wary of a note-taking app
that offers to "recognise" their handwriting, and the card is where that
worry gets answered.
"""

from __future__ import annotations

from ..core import handwriting
from .model_setup_card import ModelOffer, ModelSetupCard

INSTALL_COMMAND = 'pip install -e ".[ocr]"'


class HandwritingSetupCard(ModelSetupCard):
    """Explains what handwriting search still needs, then fetches it."""

    OFFER = ModelOffer(
        backend=handwriting,
        install_command=INSTALL_COMMAND,
        install_title="Handwriting search needs three packages",
        install_body=(
            "The recogniser is not part of the base install. From the "
            "Penultimate folder, with its environment active, run:"
        ),
        offer_title="Set up handwriting search",
        offer_body=(
            "Your pages are read on this machine and never leave it, so the "
            "model has to be downloaded once. Nothing is written back onto the "
            "page — the words only go into a search index."
        ),
    )
