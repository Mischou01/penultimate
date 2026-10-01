"""The AI Studio's engine: providers, the streaming client, keys and study actions.

Only imported once the Studio is switched on — off has to mean absent, network
code included (see ui/window/studio.py). Everything here but ``context`` and
``task`` is Qt-free, so the phone shell can take it as it is.
"""
