"""The settings of the PPA study beyond those of the presets: each entry says what a blank one means."""
from __future__ import annotations

from typing import Any

from backend.results.analysis.contracts.ppa import SETTLEMENTS, STRUCTURES


def _o(name: str, kind: str, meaning: str, unit: str | None = None, allowed: list[str] | None = None) -> dict[str, Any]:
    return {"path": f"options.ppaConfig.{name}", "type": kind, "meaning": meaning, "unit": unit, "allowed": allowed,
            "reader": "backend/results/analysis/contracts/ppa.py", "group": "ppaConfig"}


#: Fields of ``RunOption``; the hook ``option_choices`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    _o("structure", "string", "What the contract pays the seller: cfd = strike less price; floor = only when the price is below the strike; cap = the seller pays what the price is "
       "above capPrice; collar = floor and cap. Absent = cfd.", allowed=list(STRUCTURES)),
    _o("capPrice", "number", "Cap price of a cap or a collar.", "currency/MWh"),
    _o("settlement", "string", "Price the contract settles at: default = the own bus of each unit, or the mean of all buses for a block; bus = settlementBus; system = the "
       "load-weighted price of the electricity buses. Absent = default.", allowed=list(SETTLEMENTS)),
    _o("settlementBus", "string", "Bus of settlement = bus."),
    _o("includeStorage", "boolean", "With volumeType generation: the owner's storage units count too (discharge less charge). Absent = generators only."),
    _o("shape", "number[]", "24 factors on the block, one for each hour of the day from 0 h, for a peak or an own block. Absent = the same block all day.", "factor"),
    _o("shapeWeekdaysOnly", "boolean", "The block is delivered from Monday to Friday only. Absent = every day."),
    {**_o("peakShare", "number", "Of an older project: the peak block of a comparison of shapes that is gone. Nothing reads it, and the run says so.", "fraction"), "source": "unread"},
]
