"""Journal tools: the history of edits, one edit's diff, undo and revert.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_RO,
    description="The mutation journal — newest-first entries of every edit made to the session (by you or the user), with actor, kind and a summary. Read it to see what you changed. limit caps rows; before pages to older entries (id < before). Fetch a single entry's detailed diff with get_journal_diff. The run settings limitJournalEntries and limitJournalMb (blank = keep everything) remove old edits or their undo copies; notes says so.",
)
async def get_journal(limit: int = 50, before: int | None = None) -> Any:
    return await get_client().get_journal(limit, before)


@mcp.tool(
    annotations=_RO,
    description="The detailed before/after diff for one journal entry (cell-level or sheet-level), every changed cell. Use it to verify an edit landed as intended or to show the user exactly what changed.",
)
async def get_journal_diff(entry_id: int) -> Any:
    return await get_client().get_journal_diff(entry_id)


@mcp.tool(
    annotations=_MUT,
    description="Undo my last edit: undo a single journal entry by id (self-correct a bad edit). Blocked with a conflict if a LATER entry overlaps the same cells — undo the newer one first, or use revert_session. Find entry ids with get_journal.",
)
async def undo_journal_entry(entry_id: int, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Undo journal entry {entry_id}.", {"entryId": entry_id})
    return await client.undo_journal_entry(entry_id)


@mcp.tool(
    annotations=_MUT,
    description="Revert the session to a past version by undoing EVERY entry newer than to_version (newest first). A bulk rollback — use get_journal to pick the target version. Heavier than undo_journal_entry.",
)
async def revert_session(to_version: int, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Revert the session to version {to_version} (undo everything newer).", {"toVersion": to_version})
    return await client.revert_session(to_version)


# Tool areas (see catalogue.py).
declare_areas({
    "get_journal": "session",
    "get_journal_diff": "session",
    "undo_journal_entry": "session",
    "revert_session": "session",
})
