"""Adequacy module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

from .options import OPTIONS
from .run_setting import SETTINGS

Study = use("hook_registry.Study")
required_inputs = use("required_inputs.package")
_guard_partial_outages = use("outages_app.guard")
limits = use("project_settings.limits")

_log = logging.getLogger(__name__)
MODULE = "adequacy"


def _adequacy(ctx: mh.RunContext) -> dict[str, Any]:
    """Stochastic renewable ensemble vs load (A1 + A2 LOLE); None when no time-varying renewable generator.

    ``options.adequacyReadout = false`` skips it (the payload key is then None, as when the study does not run).
    Never raises into the solve: any failure (e.g. pathway snapshots are (period, timestep) tuples) degrades
    to a run note, like the Monte Carlo extras below.
    """
    from .adequacy import build_adequacy, renewable_spread
    from .scope import positive, scope_of

    if ctx.options.get("adequacyReadout", True) is False:
        return {"adequacy": None}
    number = use("utils.number")
    cfg = ctx.options.get("outageMcConfig") or {}
    try:
        variability, autocorr = renewable_spread(cfg)
        return {"adequacy": build_adequacy(
            ctx.network, max_rows=limits.of_run(ctx.options, "limitResultRows"), scope=scope_of(ctx.network, ctx.options, ctx.model),
            members=positive(cfg.get("readoutMembers"), 200, "readoutMembers"), variability=variability, autocorr=autocorr,
            seed=int(number(cfg.get("readoutSeed"), 11)),
        )}
    except Exception as exc:  # noqa: BLE001 - never sink the run over an adequacy extra
        ctx.notes.append(f"Resource adequacy could not be computed: {exc}")
        _log.warning("adequacy failed: %s", exc)
        return {"adequacy": None}


def _optional_mc(config_key: str, payload_key: str, builder_name: str, module_name: str, failure_note: str):
    """A Monte Carlo extra that runs only when ``options[config_key].enabled`` and never raises into the solve.

    The builder takes the workbook rows too, where the outage columns of the units and the flags of the carriers are.
    """

    def run(ctx: mh.RunContext) -> dict[str, Any]:
        if not bool((ctx.options.get(config_key) or {}).get("enabled")):
            return {payload_key: None}
        import importlib

        builder = getattr(importlib.import_module(f"{__package__}.{module_name}"), builder_name)
        try:
            found = builder(ctx.network, ctx.options, model=ctx.model)
            if found is None:
                ctx.notes.append(f"{failure_note} has no result: the study needs a solved run with demand and with units that can fail or have a profile.")
            return {payload_key: found}
        except Exception as exc:  # noqa: BLE001 - never sink the run over an MC extra
            ctx.notes.append(f"{failure_note} could not be computed: {exc}")
            _log.warning("%s failed: %s", module_name, exc)
            return {payload_key: None}

    return run


def refuse_unknown_carriers(model: dict[str, Any], options: dict[str, Any]) -> None:
    """Raise ``ValueError`` for a carrier that a study is to look at and that no unit of the model has."""
    held = {str(r.get("carrier") or "") for sheet in ("generators", "storage_units", "stores", "links") for r in model.get(sheet) or []} - {""}
    for block, key in (("elccConfig", "carriers"), ("convergenceConfig", "maintenanceCarriers"), ("correlatedSamplingConfig", "inflowCarriers")):
        cfg = options.get(block) or {}
        if cfg.get("enabled") and (absent := [str(c) for c in cfg.get(key) or [] if str(c) not in held]):
            raise ValueError(f"No unit of the model has the carrier {', '.join(absent)} ({block}.{key}). It has: {', '.join(sorted(held)) or 'none'}.")


def _guard_study_inputs(ctx: mh.RunContext) -> None:
    """A study that is switched on and lacks a value only the user can give is refused before the solve, with all that is wrong."""
    faults = []
    for block in ("outageMcConfig", "convergenceConfig", "correlatedSamplingConfig"):
        if (cfg := ctx.options.get(block) or {}).get("enabled"):
            try:
                required_inputs.check(block, cfg)
            except ValueError as exc:
                faults.append(str(exc))
    try:
        refuse_unknown_carriers(ctx.model or {}, ctx.options)
    except ValueError as exc:
        faults.append(str(exc))
    if faults:
        raise HTTPException(status_code=400, detail=" ".join(dict.fromkeys(faults)))


mh.register("option_choices", "reliability", lambda: OPTIONS, module=MODULE)  # the worker, which has no queue, knows the fields too
mh.register("guard", "reliability-inputs", _guard_study_inputs, module=MODULE, order=34)
mh.register("guard", "partial-outages", _guard_partial_outages, module=MODULE, order=33)
mh.register("study", "adequacy", _adequacy, module=MODULE, order=180, payload_keys=("adequacy",))
# Thermal forced-outage Monte Carlo: outage-aware LOLE/EUE with a distribution across members.
mh.register("study", "outage-mc", _optional_mc("outageMcConfig", "outageMc", "build_outage_mc", "outage_mc",
                                               "Thermal outage Monte Carlo"),
            module=MODULE, order=181, payload_keys=("outageMc",))
# ELCC / capacity credit: firm-MW-equivalent of each target carrier, bisecting on the outage-inclusive LOLE kernel.
mh.register("study", "elcc", _optional_mc("elccConfig", "elcc", "build_elcc", "elcc", "ELCC / capacity credit"),
            module=MODULE, order=182, payload_keys=("elcc",))
# Correlated multi-driver Monte Carlo (one-factor stress on demand, renewable CF, hydro inflow).
mh.register("study", "correlated-sampling",
            _optional_mc("correlatedSamplingConfig", "correlatedSampling", "build_correlated_sampling",
                         "correlated_sampling", "Correlated multi-driver Monte Carlo"),
            module=MODULE, order=183, payload_keys=("correlatedSampling",))
# Convergence-controlled outage Monte Carlo (+ maintenance placement): batches until the relative SE stabilises.
mh.register("study", "convergence",
            _optional_mc("convergenceConfig", "convergenceSampling", "build_convergence", "convergence",
                         "Convergence-controlled sampling"),
            module=MODULE, order=184, payload_keys=("convergenceSampling",))
mh.register("run_choice", "reliability", lambda: [
    mh.RunChoice("outage-mc", "add", "Outage Monte Carlo", "Lost load with random outages.",
                 place="Results > Reliability > Outage Monte Carlo", item="outageMc", option="outageMcConfig"),
    mh.RunChoice("correlated-sampling", "add", "Correlated sampling", "Random outages and weather that move together.",
                 place="Results > Reliability > Correlated sampling", item="correlatedSampling", option="correlatedSamplingConfig"),
    mh.RunChoice("elcc", "add", "ELCC / capacity credit", "How much firm capacity a unit is worth.",
                 place="Results > Reliability > ELCC / capacity credit", item="elcc", option="elccConfig"),
    mh.RunChoice("convergence", "add", "Convergence sampling", "How many samples the reliability figures need.",
                 place="Results > Reliability > Convergence sampling", item="convergence", option="convergenceConfig"),
], module=MODULE, order=150)
mh.register("run_setting", "reliability", lambda: SETTINGS, module=MODULE)
mh.register("study_index", "adequacy", lambda: [
    Study("adequacy", "Loss of load (LOLE / EENS) readout", ("adequacy",), option="adequacyReadout",
          enable="On by default on every solve of a model with a generator that has an hourly availability (generators-p_max_pu): without one there is nothing to draw, and the result is "
                 "null. options.adequacyReadout=false switches it off."),
    Study("outage-mc", "Forced-outage Monte Carlo (LOLE / EUE distribution)", ("outageMc",), option="outageMcConfig",
          enable="options.outageMcConfig={enabled: true, nMembers, seed, forcedOutageRate, mttrHours}. The rate and the repair time are used for units without their own; a unit with "
                 "neither stops the run by name."),
    Study("elcc", "Effective load-carrying capability (capacity credit)", ("elcc",), option="elccConfig",
          enable="options.elccConfig={enabled: true, ...}."),
    Study("correlated-sampling", "Correlated weather / demand sampling", ("correlatedSampling",), option="correlatedSamplingConfig",
          enable="options.correlatedSamplingConfig={enabled: true, ...}."),
    Study("convergence", "Monte-Carlo convergence of the sampled indicators", ("convergenceSampling",), option="convergenceConfig",
          enable="options.convergenceConfig={enabled: true, targetMetric: eue | lole, tolerance, batchSize, maxMembers, seed, forcedOutageRate, mttrHours}. converged is false when "
                 "maxMembers came first, when no member had a shortfall (noShortfall) or when nothing was drawn (notSampled says why). Without a unit that can fail there is no result, and "
                 "the notes of the run say it."),
], module=MODULE)
