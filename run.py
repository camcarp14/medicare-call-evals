"""Run the whole pipeline with one command.

Usage:
  python run.py

1. Grades every call with the production judge (Haiku 5.5, judge-v2). Calls
   that are already graded come from the cache, so this is free unless the
   calls, prompt or rubric changed.
2. Builds the report, the conversion file and the review queue in outputs/,
   then data/analytics.db for the MCP server.
3. Runs the test suite (the free tests; add the live ones with pytest -m llm).

Stops at the first step that fails.
"""

import subprocess
import sys

STEPS = [
    ("Grade every call", [sys.executable, "grade.py", "--set", "all", "--model", "claude-haiku-5-5"]),
    ("Build outputs", [sys.executable, "report.py"]),
    ("Build the MCP database", [sys.executable, "mcp_server/load.py"]),
    ("Run tests", [sys.executable, "-m", "pytest", "-q"]),
]

for i, (name, cmd) in enumerate(STEPS, 1):
    print(f"\n=== {i}/{len(STEPS)} {name} ===")
    if subprocess.run(cmd).returncode != 0:
        sys.exit(f"\nStopped: '{name}' failed.")

print("\nAll steps passed. See outputs/report.md")
