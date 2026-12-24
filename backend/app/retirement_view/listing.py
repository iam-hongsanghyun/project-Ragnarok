"""The units that may retire, by part, from the sheets and the settings alone: nothing is built or solved."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use
from backend.app.retirement.config import Config

rule = use("retirement_app.rule")
end_year = use("retirement_app.end_year")
row_exists_in = use("retirement_app.row_exists_in")
COMPONENTS = use("retirement_app.COMPONENTS")
cost_column = use("retirement_app.cost_column")
number = use("retirement_app.number")
per_year = use("retirement_app.per_year")
unused = use("retirement_app.unused")
get = use("retirement_app.get")
part_of = use("retirement_app.part_of")
parts = use("retirement_app.parts")
named_rows = use("retirement_app.named_rows")
why_not = use("retirement_app.why_not")
is_shedding = use("utils.is_shedding")

NOTE = ("A run also checks what only its network can say: whether a unit gives power to the electric system, and whether its cost curve needs a fixed size.")


def units(model: dict[str, Any], config: Config, part_id: str | None = None, year: int | None = None) -> dict[str, Any]:
    """What each part owns and which of it may retire with these settings.

    Args:
        model: the sheets; the series are not read.
        config: the settings (:func:`.config.parse`).
        part_id: one part; ``None`` = every part.
        year: with it, each unit also says whether it is there in that year by its age.

    Returns:
        ``{parts: [{id, label, components, carriers, enabled, units, wholeUnits, ownRules, count, mw, mayRetireMw}], units: [{part, component, name, carrier,
        mw, buildYear, lifetime, endYear, thereInYear, fixedCostPerMwYear, costColumn, unusedCost, canRetire, mayRetire, reason}], note}``. MW; currency per MW and year.

    Raises:
        ValueError: an unknown part, or a rule that finds no row.
    """
    wanted = [get(part_id)] if part_id else parts()
    named, own = named_rows(model, config)
    fixed = {k: v for p in wanted if p.fixed_sizes for k, v in p.fixed_sizes(model).items()}
    rows: list[dict[str, Any]] = []
    for component in COMPONENTS:
        for row in model.get(component) or []:
            name = str(row.get("name") or "")
            if not name or rule.flag(row.get("active")) is False or (component == "generators" and is_shedding(name, row.get("carrier"))):
                continue
            part = part_of(component, row)
            if part is None or part not in wanted:
                continue
            mine, can, cost = config.of(part.id), rule.allowed(row), per_year(row)
            chosen = can is True or (component, name) in named or (component, name) in own.get(part.id, ())
            size = number(row.get("p_nom")) or 0.0
            if not mine.enabled:
                reason: str | None = "retirement is off for this part"
            elif can is False:
                reason = "can_retire is false"
            elif not (chosen or mine.every):
                reason = "neither can_retire nor a rule names it"
            else:
                reason = why_not(sized=rule.flag(row.get("p_nom_extendable")) is True, size=size, floor=number(row.get("p_nom_min")) or 0.0, cost=cost,
                                 off_grid=False, fixed=fixed.get((component, name)))
            rows.append({
                "part": part.id, "component": component, "name": name, "carrier": str(row.get("carrier") or ""), "mw": size,
                "buildYear": number(row.get("build_year")), "lifetime": life if (life := number(row.get("lifetime"))) != float("inf") else None, "endYear": end_year(row) if number(row.get("build_year")) else None,
                "thereInYear": None if year is None else row_exists_in(row, year),
                "fixedCostPerMwYear": cost, "costColumn": cost_column(row), "unusedCost": unused(row), "canRetire": can, "mayRetire": reason is None, "reason": reason,
            })
    return {"parts": [_part(p, config, [r for r in rows if r["part"] == p.id]) for p in wanted], "units": rows, "note": NOTE}


def _part(part: Any, config: Config, rows: list[dict[str, Any]]) -> dict[str, Any]:
    mine = config.of(part.id)
    return {
        "id": part.id, "label": part.label, "components": list(part.components), "carriers": part.carriers, "enabled": mine.enabled,
        "units": "all" if mine.every else "selected", "wholeUnits": mine.whole, "ownRules": len(mine.own_rules),
        "count": len(rows), "mw": sum(r["mw"] for r in rows), "mayRetireMw": sum(r["mw"] for r in rows if r["mayRetire"]),
    }
