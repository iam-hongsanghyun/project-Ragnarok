"""Notes of an optimised stage. No exchanged table is made for text, so they are kept as rows of ``state_memory``, where the baselines keep theirs."""

from __future__ import annotations

import json

from backend.app.exchange import Row

from ..market_baseline.inputs import OWNER

DECISION = "notes"


def rows(stage: str, step: Row, texts: list[str]) -> list[Row]:
    """One row with the notes of ``stage`` in ``step``; none without notes."""
    kept = list(dict.fromkeys(texts))
    return [{"actor": OWNER, "decision": DECISION, "name": f"optimise {stage}", "item": str(step["step"]), "value": json.dumps(kept, ensure_ascii=False)}] if kept else []


def read(memory: list[Row], stage: str | None = None) -> list[str]:
    """The notes in ``state_memory``, of one stage or of all."""
    return [
        text for r in memory if r["actor"] == OWNER and r["decision"] == DECISION and (stage is None or r["name"] == f"optimise {stage}")
        for text in json.loads(str(r["value"]))
    ]
