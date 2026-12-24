"""The hooks by which the engine asks the parts, where it once imported them.

The engine (``backend/run/engine``) imports no part. A part registers here what it adds at a fixed place of the build, the solve or a read-back, with
:func:`.module_hooks.register`; a hook's ``order`` decides who comes first at one place. The kinds, in the order a run reaches them:

``workbook_upgrade``
    ``fn(model, report) -> model`` while an older workbook is brought to the current schema, after the cost columns and before the time units. It
    writes what it did into the :class:`backend.run.engine.network.cost_basis.MigrationReport`. ``model`` is not changed in place.
``model_check``
    ``fn(ctx, errors, warnings)`` at the end of ``validate_model``: append what is wrong. ``ctx``: model, scenario, options, pathway.
``horizon_step``
    ``fn(ctx)`` inside ``build_network`` as soon as the snapshots and their weights are final, before the time units and every other step: values that
    depend on the length of the run. ``ctx``: model, scenario, options, network, notes, pathway, rolling, sampling, stochastic. A ``ValueError`` is a 400.
``solve_loop``
    ``fn(ctx, solve_kwargs) -> (status, condition, note) | None``: solve the problem in rounds instead of once (line expansion). ``None`` = not
    asked for; the first answer wins.
``after_solve``
    ``fn(ctx, solve_kwargs) -> dict`` when the solution is accepted, before the results are read: a check that solves again on a copy with the arguments
    of the run. The keys join the payload; every declared ``payload_keys`` entry is present.
``time_axis``
    ``fn(sheets, labels, index, mode)`` after a transform changed the snapshots: bring the part's own time series in ``sheets`` onto ``labels`` (the
    new snapshots as text) and ``index`` (as times), in place. ``mode``: ``filter`` (a subset is kept) or ``blocks`` (a reduction).
``stored_results``
    ``fn(ctx) -> dict`` for a run that was imported with its solved series only: what the part can say of them. ``ctx``: model, scenario, options,
    network, notes, emissions_factors.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from .module_hooks import RunContext, hooks, run_payload_hooks


def upgrade_workbook(model: dict[str, Any], report: Any) -> tuple[dict[str, Any], bool]:
    """``(model, whether a part upgraded it)``. False leaves the workbook at the schema before this step, so that the step is not lost."""
    found = hooks("workbook_upgrade")
    for h in found:
        model = h.fn(model, report)
    return model, bool(found)


def check_model(ctx: RunContext, errors: list[str], warnings: list[str]) -> None:
    """Run every ``model_check`` hook; a later one sees the errors of an earlier one."""
    for h in hooks("model_check"):
        h.fn(ctx, errors, warnings)


def run_horizon_steps(ctx: RunContext) -> None:
    """Run every ``horizon_step`` hook against ``ctx.network``."""
    for h in hooks("horizon_step"):
        h.fn(ctx)


def run_solve_loop(ctx: RunContext, solve_kwargs: dict[str, Any]) -> tuple[str, str, str] | None:
    """``(status, condition, note)`` of the first ``solve_loop`` hook that solves the problem; ``None`` when none does."""
    for h in hooks("solve_loop"):
        solved = h.fn(ctx, solve_kwargs)
        if solved is not None:
            return solved
    return None


def run_after_solve(ctx: RunContext, solve_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Run the ``after_solve`` hooks; returns their payload keys (declared keys default to ``None``)."""
    return run_payload_hooks("after_solve", ctx, solve_kwargs)


def realign_time_axis(sheets: dict[str, Any], labels: list[str], index: pd.DatetimeIndex, mode: str) -> None:
    """Let every part bring its own time series in ``sheets`` onto the new snapshots."""
    for h in hooks("time_axis"):
        h.fn(sheets, labels, index, mode)


def read_stored_results(ctx: RunContext) -> dict[str, Any]:
    """What the parts say of a run that has its solved series only."""
    out: dict[str, Any] = {}
    for h in hooks("stored_results"):
        out.update(h.fn(ctx) or {})
    return out
