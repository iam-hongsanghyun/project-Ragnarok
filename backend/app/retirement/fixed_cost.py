r"""What an existing or new unit costs in a year whether it runs or not: one reading for the run, the market simulation, the ledger and the composites.

``fom_cost`` of a workbook is money per unit of capacity and YEAR. PyPSA adds its own ``fom_cost`` once per run, whatever the length of the run,
so the build of a run multiplies it by the years of the run and a PyPSA file is restated when it is read or written.

Algorithm:
    $$ f_i = \begin{cases} f_i^{fom} & \text{if stated and not } 0 \\ f_i^{ret} & \text{else, if stated} \end{cases}, \qquad F_i = f_i\,y, \qquad y = \frac{\sum_t w_t}{8760} $$
    ASCII: f = fom_cost if it is stated and not 0, else retirement_fixed_cost if stated;  F = f * y;  y = sum(w[t]) / 8760

    :math:`f_i`: fixed cost that ends when unit i closes (currency per MW and year), :math:`f_i^{fom}`: ``fom_cost``, :math:`f_i^{ret}`: ``retirement_fixed_cost``
    (both currency per MW and year), :math:`F_i`: the same for the run (currency per MW), :math:`y`: length of the run (years), :math:`w_t`: objective weight
    of a snapshot (h).

``fom_cost`` is the one fixed cost of a unit. ``retirement_fixed_cost`` is an older column for the same thing: it is read where ``fom_cost`` is blank or 0
(PyPSA's default, which a file writes out for a cell that nobody filled), so a saved project keeps its value. Where both state a cost and they differ,
``fom_cost`` holds and :func:`unused` names the other.

It imports neither a part nor the engine, so the engine may use it.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterable
from typing import Any

import pandas as pd

#: Older column for the fixed cost (currency per MW and year), read where ``fom_cost`` is blank or 0.
COST_COLUMN = "retirement_fixed_cost"
#: PyPSA's column for fixed operation and maintenance, in the workbook per MW (MWh, MVA) and year.
FOM_COLUMN = "fom_cost"
#: The workbook schema since which ``fom_cost`` is per year (``RAGNAROK_Schema``).
SCHEMA_VERSION = 5
_SAME = 1e-9


def number(value: Any) -> float | None:
    """A cell as a number; ``None`` for blank or text."""
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) else out


def cost_column(row: dict[str, Any]) -> str | None:
    """The column that states the fixed cost of a unit; ``None`` when both are blank."""
    stated = [c for c in (FOM_COLUMN, COST_COLUMN) if str(row.get(c) if row.get(c) is not None else "").strip().lower() not in ("", "nan")]
    return COST_COLUMN if len(stated) == 2 and number(row[FOM_COLUMN]) == 0 else next(iter(stated), None)


def unused(row: dict[str, Any]) -> float | None:
    """``retirement_fixed_cost`` of a row whose ``fom_cost`` states another cost and holds; ``None`` where nothing is left out."""
    other = number(row.get(COST_COLUMN))
    return other if other is not None and cost_column(row) == FOM_COLUMN and other != number(row.get(FOM_COLUMN)) else None


def unused_note(sheets: dict[str, Any], components: Iterable[str]) -> str | None:
    """The units whose ``retirement_fixed_cost`` is not used, in words; ``None`` when there are none."""
    named = [f"{r.get('name')} ({number(r.get(FOM_COLUMN)):g}, not {other:g})" for c in components for r in sheets.get(c) or [] if isinstance(r, dict) and (other := unused(r)) is not None]
    return None if not named else (f"{FOM_COLUMN} is the one fixed cost of a unit (per MW and year). {len(named)} unit(s) also state another {COST_COLUMN}, which is not used: "
                                   f"{', '.join(named[:4])}{', ...' if len(named) > 4 else ''}")


def replaced_note(sheets: dict[str, Any], components: Iterable[str]) -> str | None:
    """The units whose ``fom_cost`` is 0 and whose ``retirement_fixed_cost`` is therefore the one that counts, in words; ``None`` when there are none."""
    named = [f"{r.get('name')} ({cost:g})" for c in components for r in sheets.get(c) or []
             if isinstance(r, dict) and number(r.get(FOM_COLUMN)) == 0 and cost_column(r) == COST_COLUMN and (cost := number(r.get(COST_COLUMN)))]
    return None if not named else (f"{len(named)} unit(s) state {FOM_COLUMN} = 0 and another {COST_COLUMN}, which is the cost used (per MW and year), because PyPSA writes 0 for a cell that nobody "
                                   f"filled: {', '.join(named[:4])}{', ...' if len(named) > 4 else ''}. Empty {COST_COLUMN} where the fixed cost is really 0")


def per_year(row: dict[str, Any]) -> float | None:
    """Fixed cost of a unit (currency per MW and year): ``fom_cost``, else ``retirement_fixed_cost`` (:func:`cost_column`); ``None`` when neither states a number."""
    column = cost_column(row)
    return None if column is None else number(row.get(column))


def one_length(n: Any) -> bool:
    """Whether every investment period of a network stands for the same number of years; true without periods."""
    years = n.nyears
    return not isinstance(years, pd.Series) or not len(years) or float(years.max() - years.min()) <= _SAME * max(1.0, float(years.max()))


def run_years(n: Any) -> float:
    """Length of a run (years). With investment periods: of each period, which must be equally long, as PyPSA asks for ``overnight_cost``."""
    years = n.nyears
    if not isinstance(years, pd.Series):
        return float(years)
    if not one_length(n):
        raise ValueError(f"{FOM_COLUMN} is money per year, and the investment periods stand for different numbers of years "
                         f"({', '.join(f'{p}: {y:.4g}' for p, y in years.items())}). PyPSA has one value for all periods. Give the periods the same total weight.")
    return float(years.iloc[0]) if len(years) else 1.0


def _frames(n: Any) -> list[Any]:
    return [c.static for name in n.components.keys() if FOM_COLUMN in (c := n.components[name]).static.columns and len(c.static)]  # noqa: SIM118 - iterating the store gives components, not names


def to_run(n: Any) -> float | None:
    """Turn ``fom_cost`` of a network built from a workbook into what PyPSA reads: money for the whole run. Returns the years, ``None`` when there is no such cost."""
    frames = [f for f in _frames(n) if (pd.to_numeric(f[FOM_COLUMN], errors="coerce").fillna(0.0) != 0).any()]
    if not frames:
        return None
    years = run_years(n)
    for frame in frames:
        frame[FOM_COLUMN] = pd.to_numeric(frame[FOM_COLUMN], errors="coerce") * years
    return years


def from_run(model: dict[str, Any], n: Any) -> dict[str, Any]:
    """Rows whose ``fom_cost`` is money for the whole time axis of ``n``, as PyPSA has it, with that cost per year. ``model`` is not changed.

    Periods of unequal length have no one yearly value: the rows are then left as they are (see :func:`one_length`)."""
    out, years = dict(model), None
    if not one_length(n):
        return out
    for sheet in n.components.keys():  # noqa: SIM118
        if any(number(r.get(FOM_COLUMN)) for r in model.get(sheet) or []):
            years = run_years(n) if years is None else years
            out[sheet] = [{**r, FOM_COLUMN: r[FOM_COLUMN] / years} if number(r.get(FOM_COLUMN)) else r for r in model[sheet]]
    return out


# ── workbooks from before schema 5 ───────────────────────────────────────────

def _registers(model: dict[str, Any], sheet: str) -> list[dict[str, Any]]:
    out = []
    for row in model.get(sheet) or []:
        try:
            found = json.loads(str(row.get("json") or ""))
        except (AttributeError, ValueError):
            continue
        if isinstance(found, dict):
            out.append(found)
    return out


def _written_years(model: dict[str, Any], years: float) -> tuple[dict[str, float], dict[tuple[str, str], float]]:
    """The years by which Ragnarok itself multiplied a yearly cost: by plant id, and by ``(sheet, name)`` of the components of a P2X chain."""
    plants = {str(r.get("plantId")): number(r.get("horizonYears")) or years for r in _registers(model, "RAGNAROK_PLANTS")}
    chains: dict[tuple[str, str], float] = {}
    for reg in _registers(model, "RAGNAROK_P2X"):
        parts, costs = reg.get("components") or {}, reg.get("fixedCosts") or {}
        for role, part in parts.items():
            if isinstance(part, dict) and role in costs:
                chains[str(part.get("sheet")), str(part.get("name"))] = years
    return plants, chains


def restate(model: dict[str, Any], years: float) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, str]]]:
    """A workbook from before schema 5 with ``fom_cost`` per year.

    Composites and P2X chains wrote the yearly cost times the years of the workbook: that is undone, and a run gives the same as before. Any other value is
    kept as it is typed and now counts per year; where the workbook does not cover one year it is named, because a run charged it once before.

    Args:
        model: the sheets; not changed.
        years: length of its time axis (years).

    Returns:
        ``(model, restated rows [{sheet, name, was, perYear}], rows to look at [{sheet, name, reason}])``.
    """
    out, changed, review = dict(model), [], []
    plants, chains = _written_years(model, years)
    for sheet, rows in model.items():
        if sheet.startswith("RAGNAROK") or not isinstance(rows, list) or not any(isinstance(r, dict) and number(r.get(FOM_COLUMN)) for r in rows):
            continue
        made = []
        for row in rows:
            cost = number(row.get(FOM_COLUMN)) if isinstance(row, dict) else None
            if not cost:
                made.append(row)
                continue
            name = str(row.get("name", ""))
            written = plants.get(str(row.get("plant") or "")) or chains.get((sheet, name))
            if written and abs(written - 1.0) > _SAME:
                row = {**row, FOM_COLUMN: round(cost / written, 6)}
                changed.append({"sheet": sheet, "name": name, "was": cost, "perYear": row[FOM_COLUMN]})
            elif not written and abs(years - 1.0) > 1e-6:
                review.append({"sheet": sheet, "name": name, "reason": f"{FOM_COLUMN} = {cost:g} now counts per year. A run used to charge it once, whatever its length "
                               f"(this workbook covers {years:.4g} years); the market simulation read it per year already. Correct it if it was meant for the whole time axis."})
            made.append(row)
        out[sheet] = made
    for preset in _registers(model, "RAGNAROK_Scenarios") if abs(years - 1.0) > 1e-6 else []:
        for o in preset.get("modelOverrides") or []:
            if isinstance(o, dict) and o.get("column") == FOM_COLUMN:
                review.append({"sheet": str(o.get("sheet")), "name": str(o.get("name")), "reason": f"a saved scenario sets {FOM_COLUMN} = {o.get('value')}, which now counts per year."})
    return out, changed, review
