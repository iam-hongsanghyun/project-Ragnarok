"""What everything that adds load to a demand series reads of it: the hours of a row, the columns that are electricity, their shares, and stated weights."""
from __future__ import annotations

import contextlib
import math
from typing import Any

from .electric import electric_names
from .weightings import median_weighting_hours


def stated_weights(values: Any, length: int, what: str) -> tuple[float, ...] | None:
    """``length`` stated weights of 0 or more, one of them above 0; ``None`` when nothing is stated. Raises ``ValueError`` for anything else."""
    if values in (None, "", [], ()):
        return None
    try:
        out = tuple(float(v) for v in values)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} must hold numbers only.") from exc
    if len(out) != length:
        raise ValueError(f"{what} must list {length} values, not {len(out)}.")
    if any(not math.isfinite(v) or v < 0 for v in out) or sum(out) <= 0:
        raise ValueError(f"{what} must be 0 or more everywhere and above 0 somewhere: it says how energy is spread.")
    return out


def check_stamps(stamps: Any) -> None:
    """Refuse snapshots without a date: a shape by hour and month cannot be placed on them."""
    for s in stamps:
        text = str(s)
        date, _, clock = text.replace("T", " ", 1).partition(" ")
        if not (date[:4].isdigit() and date[5:7].isdigit() and 1 <= int(date[5:7]) <= 12 and (not clock or clock[:2].isdigit())):
            raise ValueError(f"The snapshot {text!r} is no date and time, so load that follows the hour of the day cannot be placed on it. Give dated snapshots.")


def energy_shares(rows: list[dict[str, Any]], cols: list[str], electric: list[str] | None = None) -> dict[str, float]:
    """Each column's share of the energy of the ``electric`` ones: bigger loads take more of what is added. Without energy they take equal parts."""
    taking = [c for c in cols if electric is None or c in electric]
    sums = {c: 0.0 for c in cols}
    for r in rows:
        for c in taking:
            with contextlib.suppress(TypeError, ValueError):
                sums[c] += float(r.get(c) or 0.0)
    total = sum(sums.values())
    return {c: (sums[c] / total if total > 0 else float(c in taking) / max(1, len(taking))) for c in cols}


def row_hours(model: dict, requested: float) -> float:
    """Hours one snapshot row represents: the workbook's own weighting (the snapshots sheet), else 1 h.

    The request's ``snapshotWeight`` was the run-time stride; there is none any more, so it is only used when the sheet
    carries no weighting and the request asks for more than the default (an old client).
    """
    authored = median_weighting_hours(model.get("snapshots"))
    if authored:
        return authored
    return requested if requested and requested > 0 else 1.0


def electric_columns(model: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    """The columns of a demand series that are electricity: not a load on a bus of another carrier (hydrogen, heat)."""
    electric = electric_names({str(b.get("name")): str(b.get("carrier") or "") for b in model.get("buses") or []})
    other = {str(r.get("name")) for r in model.get("loads") or [] if r.get("bus") not in (None, "") and str(r.get("bus")) not in electric}
    return [c for c in (rows[0] if rows else {}) if c not in other]
