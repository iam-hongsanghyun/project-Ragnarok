"""Hooks of economic retirement (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from . import units
from .config import COMPONENTS, OPTION_KEY, chooses, is_on, parse, settled
from .fixed_cost import replaced_note, unused_note
from .run_setting import settings

Study = use("hook_registry.Study")

MODULE = "retirement"
PAYLOAD_KEY = "retirement"


def _bad(text: object) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Retirement: {text}")


def _check_submit(data: dict[str, Any]) -> None:
    """Refuse at once what the model and the options already rule out. A chain checks this in its own hook, where its stages are known."""
    options = data.get("options") or {}
    if chooses(options) and not (options.get("chainStage") or {}).get("stepHours"):
        try:
            units.check(options)
        except ValueError as exc:
            raise _bad(exc) from None


def _submit(data: dict[str, Any]) -> dict[str, Any]:
    _check_submit(data)
    return data


def _guard(ctx: mh.RunContext) -> None:
    """Combinations that no run of a project can honour, chain or not."""
    if not is_on(ctx.options) or settled(ctx.options) is not None:
        return
    try:
        parse(ctx.options.get(OPTION_KEY))
    except ValueError as exc:
        raise _bad(exc) from None
    if modes := units.refuse_modes(ctx.options):
        raise _bad(f"it cannot be combined with {', '.join(modes)}.")
    if ctx.options.get("backend") not in (None, "", "pypsa"):
        raise _bad("it needs the PyPSA backend.")


def _build(ctx: mh.RunContext) -> None:
    """Make today's units sizes (:func:`.units.apply`); in the ST run of a chain, only charge what LT kept."""
    given = settled(ctx.options)
    if given is not None:
        units.charge(ctx.network, [{"component": r["component"], "name": r["name"], "fixedCostPerYear": r["fixedCostPerMwYear"]} for r in given["rows"]])
        return
    if not chooses(ctx.options):
        return
    config = parse(ctx.options.get(OPTION_KEY))
    n = ctx.network
    try:
        made = units.plan(n, ctx.model or {}, config)
        if bool(ctx.options.get("forceLp")) and (both := [
            u["name"] for u in made["units"] if u["unitMw"] and u["component"] in ("generators", "links") and bool(n.components[u["component"]].static.at[u["name"], "committable"])
        ]):
            raise ValueError(f"whole units and a relaxed unit commitment do not go together in PyPSA ({', '.join(both[:4])}). Switch whole units off, or in a chain "
                             "set the unit commitment of LT to off, or solve with integers.")
    except ValueError as exc:
        raise _bad(exc) from None
    units.apply(n, made)
    if left_out := unused_note(ctx.model or {}, COMPONENTS):
        ctx.notes.append(f"Retirement: {left_out}.")
    if replaced := replaced_note(ctx.model or {}, COMPONENTS):
        ctx.notes.append(f"Retirement: {replaced}.")
    mw = sum(u["before"] for u in made["units"])
    ctx.notes.append(
        f"Retirement: {len(made['units'])} unit(s) with {mw:,.6g} MW may retire{' in whole units' if all(u['unitMw'] for u in made['units']) else ''}. They cost their avoidable fixed cost only; "
        "their investment is sunk and in no cost of this run." + (f" {len(made['left'])} unit(s) stay as they are; the results say why." if made["left"] else ""))


def _read(ctx: mh.RunContext) -> dict[str, Any]:
    """The capacity kept and retired. A result read again from its outputs has it too: the plan stays with the network. The company results read ``ctx.state``."""
    given = settled(ctx.options)
    if given is not None:
        ctx.state[PAYLOAD_KEY] = {**given, "from": "LT"}
        return {PAYLOAD_KEY: ctx.state[PAYLOAD_KEY]}
    made = (getattr(ctx.network, "meta", None) or {}).get(units.META_KEY)
    if not made:  # not in ctx.state: the company results read there what the run itself chose
        return {PAYLOAD_KEY: units.report_age(ctx.network, ctx.model or {})}
    out = ctx.state[PAYLOAD_KEY] = units.report(ctx.network, made, parse(ctx.options.get(OPTION_KEY)))
    t = out["totals"]
    ctx.notes.append(f"Retirement: {t['retiredMw']:,.6g} of {t['beforeMw']:,.6g} MW retire, which saves {t['fixedCostSaved']:,.6g} {ctx.currency} of fixed cost per year. {units.PERIOD_NOTE}")
    return {PAYLOAD_KEY: out}


mh.register("submit", "retirement", _submit, module=MODULE, order=94)
mh.register("guard", "retirement", _guard, module=MODULE, order=60)
mh.register("build_step", "retirement", _build, module=MODULE, order=3)  # first: the other build steps see which sizes are open
mh.register("post_solve", "retirement", _read, module=MODULE, order=30, payload_keys=(PAYLOAD_KEY,))
mh.register("submit_check", "retirement", _check_submit, module=MODULE, order=94)
mh.register("run_choice", "retirement", lambda: [
    mh.RunChoice("retirement", "add", "Economic retirement", "Units may close where they do not earn what it costs to keep them.",
                 place="Component > Generation > Retirement > Economic retirement", item="retirement", option=OPTION_KEY,
                 notes=("Which units may retire, and whether whole units go with a relaxed unit commitment, is known only when the network is built; a run where none may stops and says so.",)),
], module=MODULE, order=120)
mh.register("run_setting", "retirement", settings, module=MODULE)
mh.register("study_index", "retirement", lambda: [
    Study("retirement", "Economic retirement: MW kept and retired per unit, fixed cost saved", ("retirement",), option="retirementConfig",
          enable="options.retirementConfig={enabled: true, units: selected | all, rules: [{component, column, values}], wholeUnits, parts: {generation | renewables | storage: the same "
                 "fields for one part}} in a single run or a chain with LT. Each unit needs its yearly fixed cost in the column fom_cost (currency per MW and year); the older "
                 "retirement_fixed_cost is read where that is blank or 0, and list_retirement_units shows which one counts. closings: one entry per closing with year, MW, rule (economics, "
                 "or age in a run with investment periods) and fixedCostEnds (currency per year). The answer is for the modelled period, not a year of closure. left lists units that could "
                 "not retire, with the reason."),
], module=MODULE)
