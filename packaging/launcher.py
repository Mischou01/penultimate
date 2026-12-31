"""Entry point for the frozen build: src.main is a package module, not a script.

A frozen build is one program, so it is also the assistant server: Claude Code
is registered to run it with ``--mcp`` (see ``mcp_server.client_command``).
``--check-extras`` is for CI: it exits non-zero unless every optional package
imports inside the build and the spell-check dictionaries are there.
"""

import sys

if sys.argv[1:2] == ["--mcp"]:
    del sys.argv[1]
    from src.mcp_server import main
elif sys.argv[1:2] == ["--check-extras"]:

    def main() -> int:
        import importlib

        failed = []
        # Imported by name: the app only reaches these lazily, so this is the
        # one place that proves the build carries them.
        for name in ("onnxruntime", "onnx_asr", "sounddevice", "yaml",
                     "huggingface_hub", "mcp"):
            try:
                importlib.import_module(name)
            except Exception as exc:
                failed.append(f"{name}: {exc}")
        # Importing proves nothing here: the dictionaries are data files.
        try:
            from spellchecker import SpellChecker

            SpellChecker(language="fr")
        except Exception as exc:
            failed.append(f"spellchecker: {exc}")
        print("\n".join(failed) or "all optional packages load")
        return 1 if failed else 0

else:
    from src.main import main

sys.exit(main())
