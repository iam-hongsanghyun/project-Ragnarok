"""The run options of the bidding studies that have no default (saved with the project like the rest of their block)."""
from __future__ import annotations

from typing import Any

#: Fields of ``RunOption``; the hook ``option_choices`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    {"path": "options.bidStrategyConfig.minMarkup", "type": "number", "unit": "as markup", "group": "bidStrategyConfig", "reader": "backend/results/analysis/bidding/optimal_bid.py",
     "meaning": "Lower end of the markup sweep; below 0 = offers below cost. Absent = 0. The offer at cost is always in the sweep."},
]
