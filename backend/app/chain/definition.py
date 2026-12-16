"""What a chain run is made of: its stages, what passes between them and how (docs/optimisation-chain.md §3.3).

A definition is data::

    {"version": 1,
     "stages": [{"id": "lt", "kind": "invest"}, {"id": "pasa", "kind": "adequacy"}, {"id": "mt", "kind": "dispatch"},
                {"id": "st", "kind": "rolling", "settings": {"window": "month", "lookaheadDays": 3}}],
     "links": [{"from": "lt", "to": "pasa", "quantity": "capacities"}, {"from": "lt", "to": "mt", "quantity": "capacities"},
               {"from": "lt", "to": "st", "quantity": "capacities"},
               {"from": "pasa", "to": "mt", "quantity": "maintenance"}, {"from": "pasa", "to": "st", "quantity": "maintenance"},
               {"from": "mt", "to": "st", "quantity": "yearly_limits", "method": "target", "band": 0.25}]}

Two stages are optional. ``invest`` (LT) chooses the capacities that the model leaves free; ``adequacy`` (PASA) gives dates to the
maintenance that has none. Every later stage gets what they decide, as fixed values, so their links are filled in when they are left out.

It is a project setting (``ragnarok:chain:definition``). Nothing is stated twice: a stage setting left out is the project's own
rolling setting, a link without method or band leaves them to the plan and the chain settings, and the settings of the MT stage
are the chain settings ``stepHours``, ``commitment`` and ``minStorageHours``. No link = that quantity does not pass.
"""
from __future__ import annotations

import json
import math
from typing import Any

from fastapi import HTTPException

from backend.pypsa.chain.paths import LIMIT, METHODS, STORAGE

from .settings import SPECS

STATE_KEY = "ragnarok:chain:definition"
VERSION = 1
QUANTITIES = (LIMIT, STORAGE)
#: Stage kinds in the order they run.
ORDER = ("invest", "adequacy", "dispatch", "rolling")
LABELS = {"invest": "LT", "adequacy": "PASA", "dispatch": "MT", "rolling": "ST"}
#: What an optional stage gives to every stage after it, always as fixed values.
FIXED = {"capacities": "invest", "maintenance": "adequacy"}
#: setting of the ST stage -> field of the run option ``rollingConfig``
ROLLING_FIELDS = {"window": "window", "windowHours": "horizonHours", "overlapHours": "overlapHours", "lookaheadDays": "lookaheadDays"}
WINDOWS = ("hours", "month")


def standard() -> dict[str, Any]:
    """LT, PASA, MT, ST with both quantities, every setting the project's own. LT does nothing when every capacity is fixed, PASA when no maintenance
    waits for dates."""
    stages = [{"id": "lt", "kind": "invest"}, {"id": "pasa", "kind": "adequacy"}, {"id": "mt", "kind": "dispatch"}, {"id": "st", "kind": "rolling", "settings": {}}]
    return {"version": VERSION, "stages": stages, "links": [*_fixed_links(stages), *({"from": "mt", "to": "st", "quantity": q} for q in QUANTITIES)]}


def _fixed_links(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The links of the optional stages; ``stages`` in the order they run."""
    return [
        {"from": stage["id"], "to": later["id"], "quantity": quantity}
        for quantity, kind in FIXED.items() for i, stage in enumerate(stages) if stage["kind"] == kind for later in stages[i + 1:]
    ]


def plan_links(definition: dict[str, Any]) -> list[dict[str, Any]]:
    """The links from MT to ST."""
    return [link for link in definition["links"] if link["quantity"] in QUANTITIES]


def has(definition: dict[str, Any], kind: str) -> bool:
    return any(s["kind"] == kind for s in definition["stages"])


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Chain definition: {detail}")


def _number(where: str, key: str, raw: Any, low: float, high: float = math.inf) -> float:
    try:
        value = math.nan if isinstance(raw, bool) else float(raw)
    except (TypeError, ValueError):
        value = math.nan
    if not (math.isfinite(value) and low <= value < high):
        raise _bad(f"{where}: {key} must be a number >= {low:g}" + ("" if math.isinf(high) else f" and < {high:g}") + f", got {raw!r}.")
    return value


def _given(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None and v != ""}


def check(raw: Any) -> dict[str, Any]:
    """The definition with blanks dropped; anything a run could not do is a 400 that names the stage or link."""
    if not isinstance(raw, dict) or raw.get("version", VERSION) != VERSION or not all(isinstance(raw.get(k), list) for k in ("stages", "links")):
        raise _bad(f"needs version {VERSION}, stages and links.")
    stages: dict[str, dict[str, Any]] = {}
    for s in raw["stages"]:
        stage = {"id": str(s.get("id") or "").strip(), "kind": s.get("kind")} if isinstance(s, dict) else {}
        if not stage.get("id") or stage["id"] in stages:
            raise _bad("every stage needs its own id.")
        where, settings = f"stage {stage['id']}", _given(s.get("settings") or {})
        if stage["kind"] == "rolling":
            unknown = sorted(set(settings) - set(ROLLING_FIELDS))
            if unknown:
                raise _bad(f"{where}: unknown setting {', '.join(unknown)}. Known: {', '.join(ROLLING_FIELDS)}.")
            if settings.get("window", "hours") not in WINDOWS:
                raise _bad(f"{where}: window must be one of {', '.join(WINDOWS)}, got {settings['window']!r}.")
            for key in ("windowHours", "overlapHours", "lookaheadDays"):
                if key in settings:
                    settings[key] = _number(where, key, settings[key], 0.0)
            if settings.get("windowHours") == 0.0:
                raise _bad(f"{where}: windowHours must be above 0.")
            stage["settings"] = settings
        elif stage["kind"] not in ORDER:
            raise _bad(f"{where}: kind must be {', '.join(f'{k} ({v})' for k, v in LABELS.items())}, got {stage['kind']!r}.")
        elif settings:
            group = {"invest": "lt", "adequacy": "pasa", "dispatch": "mt"}[stage["kind"]]
            raise _bad(f"{where}: {LABELS[stage['kind']]} takes its settings from the chain settings ({', '.join(s.key for s in SPECS if s.group == group)}).")
        stages[stage["id"]] = stage
    by_kind = {s["kind"]: s["id"] for s in stages.values()}
    if len(stages) != len(by_kind) or not {"dispatch", "rolling"} <= by_kind.keys():
        raise _bad("needs one dispatch stage (MT) and one rolling stage (ST), and at most one invest (LT) and one adequacy stage (PASA).")
    ordered = sorted(stages.values(), key=lambda s: ORDER.index(s["kind"]))
    fixed = _fixed_links(ordered)
    links: list[dict[str, Any]] = []
    for link in raw["links"]:
        link = _given(link) if isinstance(link, dict) else {}
        where = f"link {link.get('quantity')}"
        if link.get("quantity") in FIXED:
            if {k: link.get(k) for k in ("from", "to", "quantity")} not in fixed:
                raise _bad(f"{where}: must go from the {FIXED[link['quantity']]} stage ({LABELS[FIXED[link['quantity']]]}) to a later one.")
            if link.get("method", "fixed") != "fixed":
                raise _bad(f"{where}: passes as it is (method fixed), got {link['method']!r}.")
            continue
        if (link.get("from"), link.get("to")) != (by_kind["dispatch"], by_kind["rolling"]):
            raise _bad(f"{where}: must go from {by_kind['dispatch']} to {by_kind['rolling']}.")
        if link.get("quantity") not in QUANTITIES:
            raise _bad(f"{where}: an MT stage produces {' and '.join(QUANTITIES)}.")
        if any(x["quantity"] == link["quantity"] for x in links):
            raise _bad(f"{where}: stated twice. Keep one.")
        if link.get("method", METHODS[0]) not in METHODS:
            raise _bad(f"{where}: method must be one of {', '.join(METHODS)}, got {link['method']!r}.")
        if "band" in link:
            link["band"] = _number(where, "band", link["band"], 0.0, 1.0)
        links.append({k: link[k] for k in ("from", "to", "quantity", "method", "band") if k in link})
    if not links:
        raise _bad("nothing passes from MT to ST. Add a link, or run a plain rolling run.")
    return {"version": VERSION, "stages": ordered, "links": fixed + links}


def stored(state: dict[str, str] | None) -> dict[str, Any]:
    """The project's definition, or the standard one."""
    raw = (state or {}).get(STATE_KEY)
    if not raw:
        return standard()
    try:
        return check(json.loads(raw))
    except ValueError:
        raise _bad(f"project setting {STATE_KEY} is not valid JSON.") from None


def about(definition: dict[str, Any], rolling: dict[str, Any], band: float, method: str) -> str:
    """The ST stage in one line, to tell runs of one chain apart. ``band`` / ``method``: the settings a link may leave to."""
    if str(rolling.get("window") or "").lower() == "month":
        windows = f"month windows, {float(rolling.get('lookaheadDays') or 0.0):g} d look-ahead"
    elif rolling.get("horizonHours") not in (None, ""):
        windows = f"{float(rolling['horizonHours']):g} h windows, {float(rolling.get('overlapHours') or 0.0):g} h look-ahead"
    else:
        windows = f"windows of {rolling.get('horizonSnapshots')} snapshots, {rolling.get('overlapSnapshots') or 0} look-ahead"
    how = []
    for link in plan_links(definition):
        used = link.get("method", method)
        how.append(link["quantity"].replace("_", " ") + f": {used}" + (f" {link.get('band', band):g}" if used == "target" else ""))
    return "; ".join([windows, *how])


def rolling_config(definition: dict[str, Any], project: dict[str, Any] | None) -> dict[str, Any]:
    """``rollingConfig`` of the ST stage: its own settings over the run's."""
    (settings,) = (s["settings"] for s in definition["stages"] if s["kind"] == "rolling")
    out = {**(project or {}), **{ROLLING_FIELDS[k]: v for k, v in settings.items()}, "enabled": True}
    if "windowHours" in settings or "overlapHours" in settings:
        if out.get("horizonHours") in (None, ""):
            raise _bad("stage st: state windowHours too, the project's rolling settings are in snapshots.")
        if float(out.get("overlapHours") or 0.0) >= float(out["horizonHours"]):
            raise _bad(f"stage st: the overlap ({float(out['overlapHours']):g} h) must be shorter than the window ({float(out['horizonHours']):g} h).")
    return out
