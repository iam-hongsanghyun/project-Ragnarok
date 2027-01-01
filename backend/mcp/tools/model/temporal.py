"""Temporal tools: snapshots, weightings, time units, sampling and the preparation of a rolling run.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

Each write is a visible workbook step: the tool says what it changed.

* ``set_snapshots`` / ``retarget_snapshots`` - WRITE: the snapshot axis of the working model.
* ``get_time_units``              - read-only: the ``RAGNAROK_TimeUnits`` rows (ramps / UC times in hours or per hour).
* ``preview_time_units``          - read-only: the per-snapshot values a run with these options would write for PyPSA.
* ``set_time_units``              - WRITE (cheap): upsert rows (e.g. min_up_time 4 hours, ramp_limit_up 0.02 per_minute).
* ``set_weightings_from_spacing`` - WRITE (gated, confirm=true): fill the snapshot weightings from the timestamp spacing.
* ``sample_workbook``             - WRITE (gated, confirm=true): test-run sampling written into the workbook.
* ``make_noncyclic_for_rolling``  - WRITE (gated, confirm=true): cyclic storage flags false (rolling refuses cyclic storage).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _BUILD_ANN, _EDIT, _MUT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> Any:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "The ramp and unit-commitment times of the working model, as stated by the user (sheet RAGNAROK_TimeUnits): component generators | links | processes, name, "
    "attribute (ramp_limit_up / _down / _start_up / _shut_down in per_hour or per_minute, a fraction of p_nom; min_up_time / min_down_time / up_time_before / "
    "down_time_before in hours or minutes) and value. PyPSA counts these per SNAPSHOT; the run converts them with the weights it uses."))
async def get_time_units() -> Any:
    client = get_client()
    return await client._get("/api/time-units", {"session_id": client.session_id})


@mcp.tool(annotations=_RO, description=(
    "What a run with these options would write for PyPSA from the time-units rows: per row the stated value, the step in hours (smallest stores weighting) and the "
    "per-snapshot value (ramp = min(1, rate/h x step), blank when >= 1; times = ceil(hours / step)). options may carry rampConfig, samplingConfig, rollingConfig, snapshot window."))
async def preview_time_units(scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None) -> Any:
    return await _post("/api/time-units/preview", {"scenario": scenario, "options": options})


@mcp.tool(annotations=_EDIT, description=(
    "Set the ramp rate (e.g. 2 % per minute) and minimum up / down times (hours, minutes, per minute) of generators, links and CCGT units. Upsert rows of RAGNAROK_TimeUnits: each {component, name, attribute, value, unit}. Examples: {component: 'links', name: 'ccgt', attribute: 'min_up_time', value: 4, unit: 'hours'}, "
    "{component: 'generators', name: 'gas1', attribute: 'ramp_limit_up', value: 0.02, unit: 'per_minute'}. A ramp without a limit gets unit 'unlimited' and no value (needed when rampConfig is on and states no rate). replace=true replaces the whole sheet. The conversion to PyPSA's "
    "per-snapshot values happens at solve time with the run's weights."))
async def set_time_units(rows: list[dict[str, Any]], replace: bool = False, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Write {len(rows)} time-unit row(s) (replace={replace}).", {"rows": rows, "replace": replace})
    return await _post("/api/time-units/set", {"rows": rows, "replace": replace})


@mcp.tool(annotations=_MUT, description=(
    "Fill objective / stores / generators of the snapshots sheet from the timestamp spacing (each snapshot weighs the gap to the next; irregular spacing and investment "
    "periods handled). Use it when check_model reports weighting_spacing (a 4-hourly model carries weight 4, or PyPSA books a quarter of the energy). It stands in the log of the model with the original weightings kept: "
    "a repeat replaces it, remove_log_entry or go_back_in_log brings the originals back. Applied on confirm."))
async def set_weightings_from_spacing(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Write the snapshot weightings from the timestamp spacing.", {})
    return await _post("/api/model/set-weightings-from-spacing", {})


@mcp.tool(annotations=_MUT, description=(
    "Representative-day sampling for a fast test run, written into the workbook: the sampled snapshots, their weightings (objective/generators = window hours / kept hours, stores unchanged) and "
    "the (averaged) series replace the working model. options.samplingConfig = {enabled: true, mode: count|gap|average, blockSize, blockCount, gapSnapshots, "
    "scaleStartUpCosts} (mode and blockSize are needed, blockCount with count, gapSnapshots with gap; none has a default, and one left out is refused by name) plus an optional snapshotStart/snapshotCount window. Applied on confirm."))
async def sample_workbook(options: dict[str, Any], confirm: bool = False) -> Any:
    resp = await _post("/api/transform/sample", {"options": options})
    if _needs_confirm(cheap=False) and not confirm:
        return {**_preview("Replace the working model with its sampled test-run version.", {"options": options}),
                "result": {k: v for k, v in resp.items() if k != "model"}}
    await get_client().save_model(resp["model"])
    return {"status": "applied", "before": resp.get("before"), "after": resp.get("after"), "factor": resp.get("factor"), "notes": resp.get("notes")}


@mcp.tool(annotations=_MUT, description=(
    "Rolling horizon refuses cyclic storage (each window starts from the previous window's end state). This writes cyclic_state_of_charge / "
    "cyclic_state_of_charge_per_period / e_cyclic / e_cyclic_per_period = false into the working model and lists what changed. It stands in the log of the part that owns the storage "
    "(get_function_log), with the original flags kept: a repeat replaces it, remove_log_entry or go_back_in_log makes the units cyclic again. Applied on confirm."))
async def make_noncyclic_for_rolling(confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Set every cyclic storage flag to false.", {})
    return await _post("/api/model/make-noncyclic", {})


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=False
    ),
    description="Change the time step / resolution (e.g. hourly to 3-hourly) and the date window: regenerate the snapshot index over [start,end] at step_hours and reindex every temporal sheet onto it. start, end and step_hours are needed and have no default: one left out is refused, by the preview too, with the place to enter it. fill: 'tile' (cycle) or 'pad' (repeat last), needed only when the new window is longer than a series; without it that is an error. The weights and other columns of the old snapshots are taken out, which the answer says in notes. Dates like '2030-01-01'.",
)
async def retarget_snapshots(
    start: str | None = None,
    end: str | None = None,
    step_hours: float | None = None,
    fill: str | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    complete = None not in (start, end, step_hours)  # an incomplete call goes to the route, which refuses it before it reads the model
    if complete and _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Retarget snapshots to [{start}, {end}] @ {step_hours}h (fill={fill}).",
            {"start": start, "end": end, "stepHours": step_hours, "fill": fill},
        )
    return await client.retarget_snapshots(start, end, step_hours, fill)


@mcp.tool(
    annotations=_BUILD_ANN,
    description=(
        "Set the model's snapshots (time steps), replacing the snapshots sheet. Either an explicit list of timestamps, e.g. ['2030-01-01 00:00','2030-01-01 01:00'], "
        "or start + step_hours + count (Build -> Snapshots): start='2030-01-01 00:00', step_hours=1, count=8760. weight_hours is written as the snapshot "
        "weightings (objective, stores, generators), the hours each snapshot stands for; normally step_hours, or more when a few snapshots stand for a year. "
        "Without it the sheet has no weightings and PyPSA counts every snapshot as 1 hour (set_weightings_from_spacing fills them later). Time-series sheets are not changed: "
        "to move them onto a new range use retarget_snapshots."
    ),
)
async def set_snapshots(
    snapshots: list[str] | None = None,
    start: str | None = None,
    step_hours: float | None = None,
    count: int | None = None,
    weight_hours: float | None = None,
    confirm: bool = False,
) -> Any:
    ranged = (start, step_hours, count)
    if (snapshots is None) == (start is None) or (start is not None and None in ranged) or (snapshots is not None and ranged != (None, None, None)):
        return {"error": "give either snapshots, or start with step_hours and count."}
    if start is not None:
        if step_hours <= 0 or count < 1:
            return {"error": "step_hours must be above 0 and count at least 1."}
        try:
            first = datetime.fromisoformat(start.strip()).replace(tzinfo=None)
        except ValueError:
            return {"error": f"start {start!r} is not a date such as 2030-01-01 00:00."}
        snapshots = [(first + timedelta(hours=step_hours * i)).isoformat(timespec="seconds") for i in range(count)]
    if weight_hours is not None and weight_hours <= 0:
        return {"error": "weight_hours must be above 0."}
    weights = {} if weight_hours is None else dict.fromkeys(("objective", "stores", "generators"), weight_hours)
    if twice := sorted({s for s in snapshots if snapshots.count(s) > 1}):
        return {"error": f"snapshots lists {', '.join(twice[:5])} more than once: each time step has its own label."}
    rows = [{"snapshot": s, **weights} for s in snapshots]
    size = {"count": len(rows), "first": snapshots[0] if rows else None, "last": snapshots[-1] if rows else None, "weightHours": weight_hours}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set {len(rows)} snapshot(s).", {"sheet": "snapshots", **size})
    await get_client().merge_sheets({"snapshots": rows})
    return {"status": "applied", "snapshots": len(rows), **{k: size[k] for k in ("first", "last", "weightHours")}}


# Tool areas (see catalogue.py).
declare_areas({
    "get_time_units": "time_ops",
    "preview_time_units": "time_ops",
    "set_time_units": "time_ops",
    "set_weightings_from_spacing": "time_ops",
    "sample_workbook": "transforms",
    "make_noncyclic_for_rolling": "time_ops",
    "retarget_snapshots": "time_ops",
    "set_snapshots": "time_ops",
})
