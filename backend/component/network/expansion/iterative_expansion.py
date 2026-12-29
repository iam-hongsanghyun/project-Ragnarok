"""Line expansion in rounds: solve, give the grown lines their new impedance, solve again (P22)."""
from __future__ import annotations

from typing import Any

import pypsa

from backend.app.hook_registry.table import use
from backend.run.engine.optimise_options import OptimiseOptions


def run_iterative_expansion(
    network: pypsa.Network, opts: OptimiseOptions, **optimize_kwargs: Any
) -> tuple[str, str, str]:
    """Run ``optimize_transmission_expansion_iteratively`` with the parsed config.

    Line reactances are re-scaled after each LP so the expanded lines carry the
    flows their new impedance implies; iteration stops when the mean-square change
    of ``s_nom_opt`` is under ``msqThreshold`` (PyPSA 1.4 also fixed a
    zero-reactance crash here).

    Returns:
        ``(status, condition, note)``.
    """
    stated = {k: v for k, v in (opts.iterative_expansion or {}).items() if v is not None}
    cfg = {**use("scenarios.run_settings").object_default("iterativeExpansion"), **stated}  # a field the run does not state: the project setting's default
    kwargs: dict[str, Any] = {
        "msq_threshold": float(cfg["msqThreshold"]),
        "min_iterations": int(cfg["minIterations"]),
        "max_iterations": int(cfg["maxIterations"]),
        "fractional_last_unit_size": bool(cfg["fractionalLastUnitSize"]),
    }
    if cfg.get("lineUnitSize"):
        kwargs["line_unit_size"] = float(cfg["lineUnitSize"])
    if cfg.get("lineThreshold") is not None:
        kwargs["line_threshold"] = float(cfg["lineThreshold"])
    if cfg.get("linkUnitSize"):
        kwargs["link_unit_size"] = {str(k): float(v) for k, v in cfg["linkUnitSize"].items()}
    if cfg.get("linkThreshold"):
        kwargs["link_threshold"] = {str(k): float(v) for k, v in cfg["linkThreshold"].items()}
    status, condition = network.optimize.optimize_transmission_expansion_iteratively(
        **kwargs, **optimize_kwargs
    )
    iterations = getattr(network, "iteration", None)
    note = (
        "Iterative transmission expansion: "
        f"{iterations if iterations is not None else '?'} iteration(s), "
        f"msq_threshold={kwargs['msq_threshold']:g}, max_iterations={kwargs['max_iterations']}"
        + (f", line unit {kwargs['line_unit_size']:g} MVA" if "line_unit_size" in kwargs else "")
        + "."
    )
    return str(status), str(condition), note
