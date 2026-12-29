"""Names and public data sources of the climate-risk module. No value of a calculation is here: each is an input of the user.

``perils.json`` (hazard types and where their hazard sets are published), ``scenarios.json`` (names of the climate scenarios), ``sectors.json`` (names of the
sectors) and ``data_sources.json`` (public data sets with their addresses and access terms). Read-only, cached for the life of the process.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..entities import EQ_MMI, FLOOD_DEPTH_M

_DIR = Path(__file__).resolve().parent
_FILES = ("sectors", "perils", "scenarios", "data_sources")


@lru_cache(maxsize=1)
def load_libraries() -> dict[str, dict[str, Any]]:
    """The parsed files by name."""
    return {name: json.loads((_DIR / f"{name}.json").read_text(encoding="utf-8")) for name in _FILES}


def _camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(p[:1].upper() + p[1:] for p in rest)


def _camelize(node: Any) -> Any:
    """``node`` with camelCase keys and without the keys that start with ``_``."""
    if isinstance(node, dict):
        return {_camel(k): _camelize(v) for k, v in node.items() if not k.startswith("_")}
    if isinstance(node, list):
        return [_camelize(x) for x in node]
    return node


@lru_cache(maxsize=1)
def libraries_payload() -> dict[str, Any]:
    """What ``GET /api/physical-risk/libraries`` gives: ``perils, scenarios, sectors, impactFunctions, dataSources``.

    ``impactFunctions`` holds the depths and intensities a damage curve is entered at, not the damage. A peril with ``intensityUnit`` takes one
    curve for every class (``catalogCurves`` of the scenario).
    """
    raw = load_libraries()
    return {
        # Every physical peril is computed by the CLIMADA worker, and only by it.
        "perils": [{**_camelize(p), "workerGated": True} for p in raw["perils"]["perils"]],
        "scenarios": _camelize(raw["scenarios"]),
        "sectors": _camelize(raw["sectors"])["sectors"],
        "impactFunctions": {"floodDepthM": list(FLOOD_DEPTH_M), "eqMmi": list(EQ_MMI)},
        "dataSources": _camelize(raw["data_sources"]),
    }
