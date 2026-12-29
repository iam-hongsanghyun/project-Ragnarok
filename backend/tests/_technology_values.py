"""The inputs the tests state for plants, P2X chains and EV fleets (not collected: leading underscore). Test data only: the app holds no such values."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.app.composites import technologies as plant_technologies
from backend.component.demand.p2x import technologies as p2x_technologies

_DATA: dict[str, dict[str, Any]] = json.loads((Path(__file__).parent / "fixtures" / "technology_values.json").read_text(encoding="utf-8"))
#: ``{technology: {parameter: value}}``.
PLANTS: dict[str, dict[str, float]] = _DATA["plants"]
P2X: dict[str, dict[str, float]] = _DATA["p2x"]
EV_FLEET: dict[str, Any] = _DATA["ev_fleet"]


def p2x_params() -> dict[str, float]:
    """Every value a chain takes, as its ``params``."""
    return {f"{t}.{n}": v for t, body in P2X.items() for n, v in body.items() if n in (p2x_technologies.PARAMETERS.get(t) or {"parameters": {}})["parameters"]}


def plant_inputs(type_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    """The values a plant of ``type_id`` takes, as inputs of its spec."""
    if type_id == "p2x":
        return {"params": p2x_params()}
    names = {"bess": ["bess"], "ccgt": ["ccgt", "fuels"], "ocgt": ["ocgt", "fuels"]}.get(type_id) or ([spec.get("turbine"), "fuels"] if type_id.startswith("cofiring") else [])
    out: dict[str, Any] = {"params": {}} if names else {}
    for t in names:
        for n, v in PLANTS.get(t, {}).items():
            if n not in plant_technologies.PARAMETERS[t]:
                continue
            if n in plant_technologies.OWN_FIELDS:
                out[plant_technologies.OWN_FIELDS[n]] = v
            else:
                out["params"][f"{t}.{n}"] = v
    return out
