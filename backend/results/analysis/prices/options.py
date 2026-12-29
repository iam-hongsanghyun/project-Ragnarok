"""The run options of the price studies that have no default: blank keeps what the study does without them."""
from __future__ import annotations

from typing import Any

#: Fields of ``RunOption``; ``backend/app/main.py`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    {"path": "options.lmpDecompositionConfig.congestedAt", "type": "number", "unit": "fraction", "group": "lmpDecompositionConfig",
     "reader": "backend/results/analysis/prices/lmp_decomposition.py",
     "meaning": "Share of its capacity from which a line or link counts as congested. Absent = 0.99."},
]
