"""Pollutant rules (SOx, NOx, dust ...): the three sheets read, checked, edited, and shown as a run would use them.

* ``GET  /api/pollutants`` - the rows of the session, the units a factor can have, and what is wrong with the rows.
* ``POST /api/pollutants/preview`` - per generator the emission per MWh, who is not counted, and the limits of the workbook's horizon.
* ``POST /api/pollutants/set`` - add, change or remove rows, or replace whole sheets. Nothing is written when a row is wrong.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ....pypsa.network import build_components
from ...core.session import model_store
from . import limits, pollutants, report

router = APIRouter(tags=["policy-modules"])

#: request field -> (sheet, the columns that say which row it is)
LISTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "pollutants": (pollutants.SHEET, ("name", "year")),
    "factors": (pollutants.SHEET_FACTORS, ("pollutant", "carrier", "generator")),
    "abatement": (pollutants.SHEET_ABATEMENT, ("equipment", "carrier", "generator", "pollutant")),
}


def _model(session_id: str) -> dict[str, Any]:
    model = model_store.load_full_model(session_id)
    if not model:
        raise HTTPException(status_code=400, detail=f"No model loaded in session {session_id!r}.")
    return model


def _sheets(model: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {field: [dict(r) for r in model.get(sheet) or [] if isinstance(r, dict)] for field, (sheet, _) in LISTS.items()}


@router.get("/api/pollutants")
def pollutants_get(session_id: str = "default") -> dict[str, Any]:
    model = _model(session_id)
    try:
        pollutants.read_rules(model)
        problem = None
    except ValueError as exc:
        problem = str(exc)
    return {**_sheets(model), "sheets": {field: sheet for field, (sheet, _) in LISTS.items()}, "units": list(pollutants.UNITS), "problem": problem}


class PollutantsPreview(BaseModel):
    sessionId: str = "default"
    pathwayConfig: dict[str, Any] | None = None


@router.post("/api/pollutants/preview")
def pollutants_preview(body: PollutantsPreview) -> dict[str, Any]:
    model = _model(body.sessionId)
    net, _ = build_components(model, {"pathwayConfig": body.pathwayConfig} if body.pathwayConfig else {})
    try:
        plan = pollutants.apply_to_network(net, model)
        found = limits.budgets(net)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if plan is None:
        return {"pollutants": [], "abatement": [], "notes": []}
    out = []
    for p in plan["pollutants"]:
        emitted, removed = (pollutants.rate_frame(net, p, part=part).mean(axis=0) * 1000.0 for part in ("emitted", "removed"))
        rows = [g for g in net.generators.index if g in p["fuel"] or g in p["electric"]]
        out.append({
            "name": p["name"], "prices": p["prices"], "limits": p["limits"], "notCounted": p["notCounted"],
            "generators": [{"name": str(g), "carrier": str(net.generators.at[g, "carrier"]), "kgPerMwh": float(emitted.get(g, 0.0)),
                            "removedKgPerMwh": float(removed.get(g, 0.0))} for g in rows],
            "horizonLimits": [{"name": b.name, "tonnes": b.value} for b in found if b.pollutant == p["name"]],
        })
    return {"pollutants": out, "abatement": plan["abatement"], "notes": report.notes_of(plan, "currency")}


class PollutantsSet(BaseModel):
    """Rows of the sheets. A row changes the one with the same key and keeps the columns it does not name; ``remove: true`` deletes it."""

    sessionId: str = "default"
    pollutants: list[dict[str, Any]] | None = None
    factors: list[dict[str, Any]] | None = None
    abatement: list[dict[str, Any]] | None = None
    #: The given lists are the whole sheets.
    replace: bool = False


def _key(row: dict[str, Any], columns: tuple[str, ...]) -> tuple[str, ...]:
    def text(value: Any) -> str:
        blank = value is None or value != value  # NaN
        return "" if blank else f"{value:g}" if isinstance(value, float) else str(value).strip()

    return tuple(text(row.get(c)) for c in columns)


def _merged(rows: list[dict[str, Any]], changes: list[dict[str, Any]], columns: tuple[str, ...], sheet: str) -> list[dict[str, Any]]:
    out = {_key(r, columns): r for r in rows}
    if len(out) < len(rows):
        raise ValueError(f"{sheet} has two rows with the same {', '.join(columns)}. Send the whole sheet with replace")
    for change in changes:
        key, row = _key(change, columns), {k: v for k, v in change.items() if k != "remove"}
        if change.get("remove"):
            if out.pop(key, None) is None:
                raise ValueError(f"{sheet}: no row {dict(zip(columns, key, strict=True))} to remove")
        else:
            out[key] = {**out.get(key, {}), **row}
    return list(out.values())


@router.post("/api/pollutants/set")
def pollutants_set(body: PollutantsSet) -> dict[str, Any]:
    model = _model(body.sessionId)
    changed: dict[str, list[dict[str, Any]]] = {}
    try:
        for field, (sheet, columns) in LISTS.items():
            given = getattr(body, field)
            if given is not None:
                changed[sheet] = given if body.replace else _merged(_sheets(model)[field], given, columns, sheet)
        after = {**model, **changed}
        rules = pollutants.read_rules(after)
        if rules is not None:
            pollutants.check_targets(rules, *({str(r.get("name")) for r in after.get(s) or [] if isinstance(r, dict)} for s in ("carriers", "generators")),
                                     {str(r.get("carrier")) for r in after.get("generators") or [] if isinstance(r, dict)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if changed:
        model_store.merge_static_model(body.sessionId, changed)
    return {**_sheets(after), "sheetsWritten": sorted(changed)}
