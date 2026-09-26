"""CI check: the built app answers as an MCP server, the way Claude Code runs it.

Usage: python packaging/check_mcp.py <app> <workspace>
"""

import json
import os
import subprocess
import sys

app, workspace = sys.argv[1:3]
requests = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "check", "version": "0"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
]
done = subprocess.run(
    [app, "--mcp"],
    input="".join(json.dumps(r) + "\n" for r in requests),
    capture_output=True,
    text=True,
    timeout=60,
    env={**os.environ, "PENULTIMATE_WORKSPACE": workspace},
)
replies = {m.get("id"): m for m in map(json.loads, done.stdout.splitlines())}
tools = [t["name"] for t in replies.get(2, {}).get("result", {}).get("tools", [])]
if not tools:
    sys.exit(f"no tools listed (exit {done.returncode})\n{done.stdout}\n{done.stderr}")
print(f"{len(tools)} tools:", ", ".join(tools))
