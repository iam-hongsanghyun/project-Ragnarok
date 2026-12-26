"""Reading the sheets of the model: cells, snapshots, load and what stands."""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

Model = dict[str, list[dict[str, Any]]]
#: Names a column with the snapshots can have (as :mod:`backend.run.engine.network.components` reads them).
LABELS = ("snapshot", "datetime", "name", "index", "timestep")


def number(v: Any) -> float:
    """A cell as a number; blank or text = 0."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) else 0.0


def text(v: Any) -> str:
    """A cell as text; blank = empty."""
    return "" if v is None or v != v else str(v).strip()


def labels_and_weights(model: Model) -> tuple[list[Any], np.ndarray]:
    """The snapshots of the model in order, with their weights (h)."""
    rows = [r for r in model.get("snapshots") or [] if text(r.get("snapshot"))]
    w = [r.get("generators") if text(r.get("generators")) else r.get("objective") if text(r.get("objective")) else 1.0 for r in rows]
    return [r["snapshot"] for r in rows], np.array([number(x) for x in w], float)


def mean_load(model: Model) -> dict[str, float]:
    """Bus -> mean load (MW) of its loads, with the weights of the snapshots."""
    out: dict[str, float] = defaultdict(float)
    rows = model.get("loads-p_set") or []
    frame = pd.DataFrame(rows).apply(pd.to_numeric, errors="coerce") if rows else pd.DataFrame()
    weights = labels_and_weights(model)[1]
    w = weights if len(weights) == len(frame) and weights.sum() > 0 else np.ones(len(frame))
    for r in model.get("loads") or []:
        name = text(r.get("name"))
        value = float(np.average(frame[name].fillna(0.0), weights=w)) if name in frame.columns and len(frame) else number(r.get("p_set"))
        out[text(r.get("bus"))] += value
    return dict(out)


def standing_in(model: Model) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], int]]:
    """``(MW, number of extendable plants)`` by bus and carrier: generators and storage units, and links by the electricity they give."""
    mw: dict[tuple[str, str], float] = defaultdict(float)
    grow: dict[tuple[str, str], int] = defaultdict(int)
    for sheet, bus, gives in (("generators", "bus", False), ("storage_units", "bus", False), ("links", "bus1", True)):
        for r in model.get(sheet) or []:
            if not on(r):
                continue
            at = (text(r.get(bus)), text(r.get("carrier")))
            size = number(r.get("p_nom")) * ((number(r.get("efficiency")) if text(r.get("efficiency")) else 1.0) if gives else 1.0)
            if size > 0:
                mw[at] += size
            if text(r.get("p_nom_extendable")).lower() in ("true", "1", "1.0"):
                grow[at] += 1
    return dict(mw), dict(grow)


def on(row: dict[str, Any]) -> bool:
    """Whether a component is active; blank = yes."""
    return text(row.get("active")).lower() not in ("false", "0", "0.0")


def period_of(row: dict[str, Any]) -> str:
    """The investment period of a row; empty without one."""
    return text(row.get("period")).removesuffix(".0")


def moment(label: Any) -> str:
    """A time label as ``YYYY-MM-DD HH:MM:SS``, so that ``2030-01-01T13:00:00`` and ``2030-01-01 13:00`` are one time. Any other label stays as it is."""
    plain = text(label).replace("T", " ")
    if plain[4:5] != "-":
        return plain
    plain = plain.removesuffix(".000")
    return plain + {10: " 00:00:00", 16: ":00"}.get(len(plain), "")


def by_snapshot(model: Model, sheet: str, names: list[str]) -> pd.DataFrame:
    """Columns of a sheet of series on the snapshots of the model, in their order; NaN where the sheet has nothing, and no column where it has none.

    Rows match by snapshot and investment period, as :func:`.entry.add` writes them; a sheet without periods counts for each. As many rows as snapshots that match none are taken in order.
    """
    snapshots, found = [r for r in model.get("snapshots") or [] if text(r.get("snapshot"))], model.get(sheet) or []
    known = set().union(*found)
    there = [n for n in dict.fromkeys(names) if n in known]
    values = pd.DataFrame({n: pd.to_numeric(pd.Series([r.get(n) for r in found], dtype=object), errors="coerce") for n in there}, dtype=float)
    label = next((c for c in LABELS if any(c in r for r in found[:1])), "snapshot")
    at = {(period_of(r), moment(r.get(label))): i for i, r in enumerate(found)}
    row = [at.get((period_of(s), when), at.get(("", when), -1)) for s in snapshots for when in [moment(s["snapshot"])]]
    if max(row, default=-1) < 0 and len(found) == len(snapshots):
        row = list(range(len(found)))
    return values.reindex(row).reset_index(drop=True)
