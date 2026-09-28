"""CI check: the built app answers as an MCP server, the way Claude Code runs it.

Usage: python packaging/check_mcp.py <app> <workspace>
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from src.io.file_io import save_workspace
from src.model.notebook import Notebook

app, workspace = sys.argv[1:3]
# The smoke test only makes the folder; the server rightly refuses to serve
# one that holds no notebook.
if not (Path(workspace) / "workspace.json").is_file():
    save_workspace(workspace, Notebook(title="Check"))
requests = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "check", "version": "0"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
]
# Input stays open until the tool list is back, as a real client's does:
# closing it straight after the requests let the server shut down with the
# last reply still unwritten.
server = subprocess.Popen(
    [app, "--mcp"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    env={**os.environ, "PENULTIMATE_WORKSPACE": workspace},
)
deadline = threading.Timer(60, server.kill)
deadline.daemon = True
deadline.start()
server.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
server.stdin.flush()
replies = {}
for line in server.stdout:
    message = json.loads(line)
    replies[message.get("id")] = message
    if 2 in replies:
        break
server.stdin.close()
try:
    server.wait(10)
except subprocess.TimeoutExpired:
    server.kill()
tools = [t["name"] for t in replies.get(2, {}).get("result", {}).get("tools", [])]
if not tools:
    sys.exit(
        f"no tools listed (exit {server.wait()})\n{replies}\n{server.stderr.read()}"
    )
print(f"{len(tools)} tools:", ", ".join(tools))
