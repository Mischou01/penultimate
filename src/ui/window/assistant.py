"""MainWindow's side of assistant access over MCP.

Turning the workspace server on or off, read-only mode, and registering it with
Claude Code. The server itself is src/mcp_server.py, the penultimate-mcp entry
point.
"""

from __future__ import annotations

import importlib.util
import shlex
import shutil
import subprocess

from ...core.preferences import flush as flush_prefs
from ...core.preferences import get_pref, set_pref


class AssistantAccessMixin:
    def _on_mcp_access_toggled(self, enabled: bool) -> None:
        # The server process reads the preference on every call, so there is
        # nothing here to start or stop — the switch *is* the door. It has to
        # be on disk before this returns, though: another process cannot see a
        # QSettings write that is still sitting in memory.
        set_pref("mcp_enabled", bool(enabled))
        flush_prefs()

    def _on_mcp_read_only_toggled(self, enabled: bool) -> None:
        set_pref("mcp_read_only", bool(enabled))
        flush_prefs()

    def _add_mcp_to_claude_code(self) -> None:
        """Register the server with the Claude Code CLI, at user scope.

        User scope rather than the default per-project one: a notebook is not
        one project's business, and someone who asks for this once should not
        have to ask again in the next folder they open.
        """
        window = self._settings_window
        if window is None:
            return
        from ...mcp_server import client_command

        try:
            done = subprocess.run(
                [
                    # which() so Windows finds the npm install's claude.cmd,
                    # which a bare name without a shell never resolves to.
                    shutil.which("claude") or "claude",
                    "mcp",
                    "add",
                    "--scope",
                    "user",
                    "penultimate",
                    "--",
                    *client_command(),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            window.set_mcp_message(f"Could not run the Claude Code CLI: {exc}")
            return
        if done.returncode == 0:
            window.set_mcp_message(
                "Added to Claude Code. Start a new session there and ask it "
                "about your notes."
            )
            return
        # The CLI says why far better than we could guess — already added,
        # not logged in, no config to write to.
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        window.set_mcp_message(detail[-1] if detail else "The CLI refused.")

    def _push_mcp_state(self) -> None:
        """Tell the settings page what is true right now.

        Everything here is measured rather than remembered: whether the extras
        are installed, whether the Claude Code CLI exists, and which notebook a
        client would be handed — all of which can change between two openings
        of this window.
        """
        window = self._settings_window
        if window is None:
            return
        from ...mcp_server import client_command, client_config_json

        argv = client_command()
        window.set_mcp_state(
            enabled=bool(get_pref("mcp_enabled")),
            read_only=bool(get_pref("mcp_read_only")),
            command=shlex.join(argv),
            config=client_config_json(argv),
            workspace=str(self.current_workspace_path or ""),
            installed=importlib.util.find_spec("mcp") is not None,
            claude_cli=shutil.which("claude") is not None,
        )
