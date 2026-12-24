"""Adequacy module hooks (see :mod:`backend.app.hook_registry.module_hooks`)."""
from __future__ import annotations

import logging
from typing import Any

from backend.app.project_settings import limits
from backend.app.hook_registry import module_hooks as mh

from backend.app.outages.partial_outages import guard as _guard_partial_outages

_log = logging.getLogger(__name__)
MODULE = "adequacy"


def _adequacy(ctx: mh.RunContext) -> dict[str, Any]:
    """Stochastic renewable ensemble vs load (A1 + A2 LOLE); None when no time-varying renewable generator.

    ``options.adequacyReadout = false`` skips it (the payload key is then None, as when the study does not run).
    Never raises into the solve: any failure (e.g. pathway snapshots are (period, timestep) tuples) degrades
    to a run note, like the Monte Carlo extras below.
    """
    from .adequacy import build_adequacy

    if ctx.options.get("adequacyReadout", True) is False:
        return {"adequacy": None}
    try:
        return {"adequacy": build_adequacy(ctx.network, max_rows=limits.of_run(ctx.options, "limitResultRows"))}
    except Exception as exc:  # noqa: BLE001 - never sink the run over an adequacy extra
        ctx.notes.append(f"Resource adequacy could not be computed: {exc}")
        _log.warning("adequacy failed: %s", exc)
        return {"adequacy": None}


def _optional_mc(config_key: str, payload_key: str, builder_name: str, module_name: str, failure_note: str,
                 *, unit_rates: bool = True):
    """A Monte Carlo extra that runs only when ``options[config_key].enabled`` and never raises into the solve.

    ``unit_rates``: the builder takes the workbook rows, where the per-unit outage columns are.
    """

    def run(ctx: mh.RunContext) -> dict[str, Any]:
        if not bool((ctx.options.get(config_key) or {}).get("enabled")):
            return {payload_key: None}
        import importlib

        builder = getattr(importlib.import_module({"convergence": "backend.app.studies.adequacy.convergence", "outage_mc": "backend.app.studies.adequacy.outage_mc"}.get(module_name, f"{__package__}.{module_name}")), builder_name)
        try:
            return {payload_key: builder(ctx.network, ctx.options, **({"model": ctx.model} if unit_rates else {}))}
        except Exception as exc:  # noqa: BLE001 - never sink the run over an MC extra
            ctx.notes.append(f"{failure_note} could not be computed: {exc}")
            _log.warning("%s failed: %s", module_name, exc)
            return {payload_key: None}

    return run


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
                         "correlated_sampling", "Correlated multi-driver Monte Carlo", unit_rates=False),
            module=MODULE, order=183, payload_keys=("correlatedSampling",))
# Convergence-controlled outage Monte Carlo (+ maintenance placement): batches until the relative SE stabilises.
mh.register("study", "convergence",
            _optional_mc("convergenceConfig", "convergenceSampling", "build_convergence", "convergence",
                         "Convergence-controlled sampling"),
            module=MODULE, order=184, payload_keys=("convergenceSampling",))
