"""The partial-outage columns of a workbook: checked before a run, read as a list and written back (screen and MCP).

The columns are described in :mod:`.outage_rates`, the three-state chain in :mod:`backend.app.outages.samples`.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use
from backend.app.outages import parts
from backend.app.outages.outage_rates import (
    PARTIAL_COLUMNS,
    PARTIAL_RATE_COLUMN,
    RATE_COLUMN,
    NotStatedError,
    partial_outages,
    stated,
    unit_outage_rates,
)
from backend.app.outages.samples import COMPONENTS

weather_driven = use("utils.weather_driven")
is_on = use("utils.is_on")
is_shedding = use("utils.is_shedding")
number = use("utils.number")
input_of = use("required_inputs.input_of")

#: Run options that sample outages with a rate of their own for units that state none.
with_field = use("hook_registry.with_field")


def _studies() -> tuple[str, ...]:
    """The studies that draw outages: their settings have a rate and a time to repair for the units that state none."""
    return with_field("forcedOutageRate", "mttrHours")


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or (isinstance(value, float) and pd.isna(value))


def described(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Every row of the workbook with a partial-outage cell: ``{component, name}`` and the three columns. ``component`` is the sheet."""
    return use("required_inputs.once")("partial_outages", model, lambda: [
        {"component": sheet, "name": str(row.get("name") or ""), **{c: None if _blank(row.get(c)) else row[c] for c in PARTIAL_COLUMNS}}
        for sheet, rows in model.items() if isinstance(rows, list) and "-" not in sheet and not sheet.startswith("RAGNAROK_")
        for row in rows if isinstance(row, dict) and not all(_blank(row.get(c)) for c in PARTIAL_COLUMNS)
    ])


def check(model: dict[str, Any], default_rates: Iterable[float] = (), *, chain: bool = False) -> None:
    """Refuse partial outages that cannot be read, contradict each other or stand where nothing fails (``ValueError``, naming the unit).

    Args:
        model: the workbook rows.
        chain: the run is a chain that draws outages. It draws none for weather-driven units, so theirs are refused there; the
            reliability studies draw them, times the profile.
        default_rates: the outage rates that this run gives to generators with a blank ``forced_outage_rate`` (share of time).
    """
    rows, weather = described(model), weather_driven(model.get("carriers"))
    for row in rows:
        unit = f"{row['component']} {row['name']}"
        if row["component"] not in COMPONENTS:
            raise ValueError(f"{unit}: {PARTIAL_RATE_COLUMN} and its columns work only on {' and '.join(COMPONENTS)}.")
    for sheet in COMPONENTS:
        names = [r["name"] for r in rows if r["component"] == sheet]
        if not names:
            continue
        rate = stated(model, sheet, PARTIAL_RATE_COLUMN, names)
        for row in model[sheet]:
            name, carrier = str(row.get("name") or ""), str(row.get("carrier") or "")
            if sheet == "generators" and name in names and rate[name] > 0 and (is_shedding(name, carrier) or (chain and weather(carrier))):
                raise ValueError(f"generators {name}: {PARTIAL_RATE_COLUMN} is stated, but "
                                 + ("load shedding is not a plant and cannot fail. Clear it." if is_shedding(name, carrier) else
                                    "a chain draws no forced outages for wind, solar and other weather-driven units, so it would be left out. Switch the outages of the "
                                    "chain off, or clear it and put a lower availability into p_max_pu."))
        for default in {0.0, *(default_rates if sheet == "generators" else ())}:
            rates, repairs = unit_outage_rates(None, model, names, default_rate=default, default_repair_hours=1.0, sheet=sheet)
            partial_outages(None, model, names, rates, repairs, sheet=sheet)


def write(model: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The sheets that change when ``rows`` become all partial outages of the workbook. A unit that is not named loses its own.

    Args:
        model: the workbook rows; not changed.
        rows: as :func:`described` gives them.

    Raises:
        ValueError: as :func:`check`, or a unit that the model does not have or that is named twice.
    """
    wanted: dict[tuple[str, str], dict[str, Any]] = {}
    for i, row in enumerate(rows, start=1):
        key = (str(row.get("component") or "").strip().lower(), str(row.get("name") or "").strip())
        if key[0] not in COMPONENTS or not any(str(r.get("name")) == key[1] for r in model.get(key[0]) or []):
            raise ValueError(f"row {i}: the model has no {' '.join(k for k in key if k) or 'unit'} among its {' and '.join(COMPONENTS)}.")
        if key in wanted:
            raise ValueError(f"row {i}: {' '.join(key)} is named twice.")
        if unknown := set(row) - {"component", "name", *PARTIAL_COLUMNS}:
            raise ValueError(f"row {i}: unknown column {', '.join(sorted(unknown))}. The columns are {', '.join(PARTIAL_COLUMNS)}.")
        if all(_blank(row.get(c)) for c in PARTIAL_COLUMNS):
            raise ValueError(f"row {i}: {' '.join(key)} states nothing. Remove the row, or state {PARTIAL_RATE_COLUMN}.")
        wanted[key] = {c: None if _blank(row.get(c)) else row[c] for c in PARTIAL_COLUMNS}
    out = {}
    for sheet in COMPONENTS:
        new = []
        for row in model.get(sheet) or []:
            values = wanted.get((sheet, str(row.get("name"))), {})
            new.append({**row, **{c: values.get(c) for c in PARTIAL_COLUMNS if c in row or c in values}})
        if new != (model.get(sheet) or []):
            for c in PARTIAL_COLUMNS:  # numbers typed as text become numbers
                for name, v in stated({sheet: new}, sheet, c, [n for s, n in wanted if s == sheet]).dropna().items():
                    next(r for r in new if str(r.get("name")) == name)[c] = float(v)
            out[sheet] = new
    check({**model, **out})
    return out


def refuse_blank(model: dict[str, Any], options: dict[str, Any]) -> None:
    """Stop a study that draws outages when a generator that can fail has no rate, or no repair time, of its own and the study states none (``ValueError``).

    A value that is stated and wrong is not looked at here: the study says so in the notes of the run.
    """
    for key in _studies():
        cfg = options.get(key) or {}
        if not cfg.get("enabled"):
            continue
        assets = parts.Assets(model)
        names = [str(r.get("name")) for r in assets.rows("generators")
                 if parts.fails(assets, "generators", r) == parts.DEFAULT and (number(r.get("p_nom")) > 0 or is_on(r.get("p_nom_extendable")))]
        try:
            rate, hours = (None if _blank(cfg.get(f)) else float(cfg[f]) for f in ("forcedOutageRate", "mttrHours"))
            unit_outage_rates(None, model, names, default_rate=rate, default_repair_hours=hours)
        except NotStatedError as exc:
            raise input_of(key, "forcedOutageRate" if exc.column == RATE_COLUMN else "mttrHours").error(of=", ".join(exc.names)) from None
        except (TypeError, ValueError):
            continue  # a value that cannot be used stays with the study


def guard(ctx: mh.RunContext) -> None:
    """Stop a run whose partial outages cannot be used, before anything is built. Without partial outages it does nothing."""
    try:
        refuse_blank(ctx.model, ctx.options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not described(ctx.model):
        return
    studies = [ctx.options.get(k) or {} for k in _studies()]
    rates = [float(c["forcedOutageRate"]) for c in studies if c.get("enabled") and not _blank(c.get("forcedOutageRate"))]
    chain = ctx.options.get("chainSettings") or {}
    draws = chain.get("outages", "off") != "off" or chain.get("adequacyLoop") == "on"
    try:
        check(ctx.model, rates, chain=draws)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Partial outages: {exc}") from None
