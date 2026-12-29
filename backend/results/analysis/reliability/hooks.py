"""Adequacy module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use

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


def _guard_study_inputs(ctx: mh.RunContext) -> None:
    """A study that is switched on and lacks a value only the user can give is refused before the solve."""
    from .convergence import maintenance_weeks_of
    from .correlated_sampling import check_drivers
    from .scope import check_outage_inputs

    def on(block: str) -> dict[str, Any] | None:
        cfg = ctx.options.get(block) or {}
        return cfg if cfg.get("enabled") else None

    try:
        for block in ("outageMcConfig", "elccConfig", "convergenceConfig"):
            if cfg := on(block):
                check_outage_inputs(ctx.model, cfg, block)
        if (cfg := on("convergenceConfig")) and cfg.get("maintenanceEnabled"):
            maintenance_weeks_of(cfg)
        if cfg := on("correlatedSamplingConfig"):
            check_drivers(cfg)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
