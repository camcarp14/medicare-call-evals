r"""Add this MCP server to Claude Desktop's config, keeping everything else.

Usage (from the repo folder, with the venv active):
  python mcp_server/install_claude_desktop.py
  python mcp_server/install_claude_desktop.py "C:\path\to\claude_desktop_config.json"

Finds claude_desktop_config.json, saves a backup next to it, and adds (or
updates) one entry under "mcpServers". Nothing else in the file changes.
Then fully quit Claude Desktop and open it again.
"""

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

SERVER_NAME = "medicare-call-evals"
SERVER_FILE = Path(__file__).resolve().parent / "server.py"


def find_config():
    candidates = []
    appdata, local = os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")
    if appdata:
        candidates.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    if local:   # newer installs keep it under Claude-Data
        candidates += sorted((Path(local) / "Claude-Data").glob("*/claude_desktop_config.json"))
    if local:   # Microsoft Store installs keep it here instead
        candidates += sorted((Path(local) / "Packages").glob(
            "*Claude*/LocalCache/Roaming/Claude*/claude_desktop_config.json"))
    candidates.append(Path.home() / "Library/Application Support/Claude/claude_desktop_config.json")  # Mac
    for path in candidates:
        if path.exists():
            return path
    raise SystemExit("Couldn't find claude_desktop_config.json. In Claude Desktop, open "
                     "Settings > Developer > Edit Config once so the file gets created, then run this again.")


def main():
    if ".venv" not in sys.executable:
        raise SystemExit(f"Run this with the project's venv active. Current Python: {sys.executable}")

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else find_config()
    if not path.exists():
        raise SystemExit(f"No file at {path}")
    text = path.read_text(encoding="utf-8").strip()
    try:
        config = json.loads(text) if text else {}
    except json.JSONDecodeError as err:
        raise SystemExit(f"{path} isn't valid JSON right now ({err}). Fix or undo your edits to it first.")

    backup = path.with_name(f"claude_desktop_config.backup-{datetime.now():%Y%m%d-%H%M%S}.json")
    shutil.copy2(path, backup)

    servers = config.setdefault("mcpServers", {})
    servers[SERVER_NAME] = {"command": sys.executable, "args": [str(SERVER_FILE)]}
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")

    print(f"Added '{SERVER_NAME}' to {path}")
    print(f"  command: {sys.executable}")
    print(f"  server:  {SERVER_FILE}")
    print(f"Backup of the old file: {backup}")
    print(f"Servers now configured: {', '.join(servers)}")
    print("\nNow fully quit Claude Desktop (right-click its tray icon > Quit) and open it again.")


if __name__ == "__main__":
    main()
