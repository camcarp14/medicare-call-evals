"""MCP server for the Medicare call evals.

Claude Desktop starts this file in the background and talks to it. Each
function marked @mcp.tool() becomes a tool Claude can call.

The database is opened read-only, so nothing Claude does can change a grade.
"""

import sqlite3
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# Find the database relative to this file, not the current folder.
# Claude Desktop starts the server from its own folder, so "data/evals.db" would fail.
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "evals.db"

mcp = MCPServer("medicare-call-evals")


def connect():
    """Open evals.db read-only. ToolError messages are shown to Claude, so it can tell you what's wrong."""
    if not DB_PATH.exists():
        raise ToolError(f"evals.db not found at {DB_PATH}")
    return sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True)


@mcp.tool()
def ping(name: str) -> str:
    """Check that the call analytics server is running."""
    return f"Hi {name}, the call analytics server is up."


@mcp.tool()
def count_calls() -> str:
    """Count how many synthetic Medicare calls have been graded."""
    db = connect()
    try:
        (n,) = db.execute("SELECT COUNT(DISTINCT call_id) FROM results").fetchone()
    finally:
        db.close()
    return f"{n} graded calls in the database."


if __name__ == "__main__":
    mcp.run()
