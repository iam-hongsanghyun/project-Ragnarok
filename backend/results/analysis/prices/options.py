"""The settings of the price studies beyond those of the presets: each entry says what a blank one means."""
from __future__ import annotations

from typing import Any

#: Fields of ``RunOption``; the hook ``option_choices`` adds them to the reference of the run options.
OPTIONS: list[dict[str, Any]] = [
    {"path": "options.lmpDecompositionConfig.congestedAt", "type": "number", "unit": "fraction", "group": "lmpDecompositionConfig",
     "reader": "backend/results/analysis/prices/lmp_decomposition.py",
     "meaning": "Share of its capacity from which a line or link counts as congested. Absent = 0.99."},
    {"path": "options.lmpDecompositionConfig.priceTolerance", "type": "number", "unit": "currency/MWh", "group": "lmpDecompositionConfig",
     "reader": "backend/results/analysis/prices/lmp_decomposition.py",
     "meaning": "Largest price difference between buses that still counts as one price for the whole system. Absent = 0.000001."},
    {"path": "options.lmpDecompositionConfig.offBelowMw", "type": "number", "unit": "MW", "group": "lmpDecompositionConfig",
     "reader": "backend/results/analysis/prices/price_formation.py",
     "meaning": "For the price formation of every run, also when the decomposition is off: output below which a unit counts as off. Absent = 0.001."},
]
