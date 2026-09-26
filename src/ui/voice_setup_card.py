"""Dictation's words for the model setup card.

The faces, the bar and the "Hide is not cancel" rule all live in
:mod:`ui.model_setup_card`. This is what dictation says on them.
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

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

# A download carries both packages, but on Linux the microphone goes through
# the system's PortAudio (see packaging/penultimate.spec) — so there, missing
# means that library, and the fix is the distro's package manager.
_PORTAUDIO = {
    "debian": "sudo apt install libportaudio2",
    "ubuntu": "sudo apt install libportaudio2",
    "fedora": "sudo dnf install portaudio",
    "rhel": "sudo dnf install portaudio",
    "arch": "sudo pacman -S portaudio",
    "suse": "sudo zypper install portaudio",
}


def portaudio_command(os_release: Path = Path("/etc/os-release")) -> str:
    """The line that installs PortAudio here, guessed from the distro."""
    try:
        fields = dict(
            line.split("=", 1)
            for line in os_release.read_text(encoding="utf-8").splitlines()
            if "=" in line
        )
    except OSError:
        fields = {}
    names = " ".join(fields.get(k, "") for k in ("ID", "ID_LIKE")).replace('"', "")
    for name in names.split():
        for family, command in _PORTAUDIO.items():
            if family in name:
                return command
    return "Install PortAudio (libportaudio) from your distribution"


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
    if getattr(sys, "frozen", False) and sys.platform.startswith("linux"):
        OFFER = dataclasses.replace(
            OFFER,
            install_command=portaudio_command(),
            install_title="Dictation needs PortAudio",
            install_body=(
                "The microphone is reached through your system's PortAudio "
                "library, which is not installed. Install it, then restart "
                "Penultimate:"
            ),
        )
