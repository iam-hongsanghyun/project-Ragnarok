"""Build the problem of a run without solving it.

``run_pypsa(..., before_solve=...)`` goes the run's own way (the checks, the modules, the network, every constraint a
module adds) and hands over at the moment the run would start to compute. What is built here is therefore what the
solver would get, and what fails here is what the run would fail with.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pypsa

from backend.app.hook_registry.table import use as from_table


class _Stop(BaseException):
    """Ends the run before it computes. Not an ``Exception``: the run reports those as a failed solve."""


def build_problem(
    model: dict[str, list[dict[str, Any]]],
    scenario: dict[str, Any],
    options: dict[str, Any] | None = None,
    use: Callable[[pypsa.Network], None] | None = None,
) -> dict[str, Any]:
    """Build what ``run_pypsa`` would solve first.

    Args:
        model: The workbook model, ``{sheet: rows}``.
        scenario: The run's scenario.
        options: The run's options.
        use: Called with the network once its ``model`` holds the problem (to write it to a file). Not called for a
            run that solves no optimisation problem.

    Returns:
        ``{snapshots, components: {list name: count}, variables, constraints, notes}``. ``variables`` and
        ``constraints`` are ``None`` for a power flow, a contingency study or a market simulation. A rolling run
        has those of its first window, a two-stage run those of its first stage.

    Raises:
        HTTPException: As the run itself refuses the model, the settings or the network.
    """
    run_pypsa = from_table("results_engine.run_pypsa")

    out: dict[str, Any] = {}

    def stop(n: pypsa.Network, notes: list[str], is_problem: bool) -> None:
        if is_problem and use is not None:
            use(n)
        out.update(
            snapshots=len(n.snapshots),
            components={c.list_name: len(c.static) for c in n.components if len(c.static)},
            variables=int(n.model.nvars) if is_problem else None,
            constraints=int(n.model.ncons) if is_problem else None,
            notes=list(notes),
        )
        raise _Stop

    try:
        run_pypsa(model, scenario, options, before_solve=stop)
    except _Stop:
        return out
    raise RuntimeError("The run ended without reaching a solve.")
