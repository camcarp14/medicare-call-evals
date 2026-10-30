"""Approve or reject a drafted conversion batch. Run by a PERSON, in a terminal.

Usage:
  python mcp_server/approve.py                    list batches
  python mcp_server/approve.py B-0001             review, then type the ID to approve
  python mcp_server/approve.py B-0001 --reject    reject it instead

This is deliberately not an MCP tool. Claude can draft a batch and tell you
it's ready, but nothing it can call will release one.
"""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ops   # noqa: E402


def show(info):
    print(f"\n{info['batch_id']}  [{info['status']}]  created {info['created_at']}")
    print(f"  {info['n_conversions']} conversions, ${info['total_value']:,.2f} total")
    print(f"  file:  {info['draft_file']}")
    print(f"  calls: {', '.join(info['call_ids'])}")
    if info["decided_by"]:
        print(f"  {info['status']} by {info['decided_by']} at {info['decided_at']}")


def main():
    db = ops.connect()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        batches = ops.list_batches(db)
        if not batches:
            print("No batches yet. Ask Claude to draft one.")
        for b in batches:
            show(b)
        return

    batch_id, rejecting = args[0], "--reject" in sys.argv
    info = ops.batch_info(db, batch_id)
    if info is None:
        sys.exit(f"No batch {batch_id}.")
    show(info)
    if info["status"] != "draft":
        sys.exit(f"\n{batch_id} is already {info['status']}. Nothing to do.")

    verb = "reject" if rejecting else "approve"
    typed = input(f"\nType {batch_id} to {verb} it (anything else cancels): ").strip()
    if typed != batch_id:
        ops.audit(db, f"person:{getpass.getuser()}", f"{verb}_batch", {"batch_id": batch_id}, "cancelled")
        sys.exit("Cancelled. Nothing changed.")

    actor = f"person:{getpass.getuser()}"
    try:
        if rejecting:
            note = input("Reason (optional): ").strip()
            info = ops.reject_batch(db, batch_id, actor, note)
        else:
            info = ops.approve_batch(db, batch_id, actor)
    except ValueError as err:
        ops.audit(db, actor, f"{verb}_batch", {"batch_id": batch_id}, f"refused: {err}")
        sys.exit(f"Refused: {err}")
    ops.audit(db, actor, f"{verb}_batch", {"batch_id": batch_id}, info["status"])
    print(f"\n{batch_id} {info['status']}." + (f" File: {info['approved_file']}" if info["approved_file"] else ""))


if __name__ == "__main__":
    main()
