"""Line expansion in rounds: solve, give the grown lines their new impedance, solve again (P22)."""
from __future__ import annotations

from typing import Any

import pypsa
from fastapi import HTTPException
from pypsa.optimization.abstract import discretized_capacity

from backend.app.hook_registry.table import use
from backend.run.engine.optimise_options import OptimiseOptions

ROUND_UP_FROM = 0.3  # PyPSA's own share of a unit from which it is rounded up, where the run states none


def refuse_unusable_links(config: dict[str, Any], links: list[dict[str, Any]]) -> None:
    """Refuse a unit size or threshold of a link that the model does not have or that cannot expand: it would change nothing (HTTP 400)."""
    sizes = config.get("linkUnitSize") or {}
    grows = {str(r.get("name")): str(r.get("p_nom_extendable")).strip().lower() in ("true", "1", "1.0", "yes") for r in links}
    bad = [f"linkUnitSize names {n!r}, which is " + ("not extendable (links.p_nom_extendable is off)" if n in grows else "no link of the model")
           for n in map(str, sizes) if not grows.get(n)]
    bad += [f"linkThreshold names {n!r}, which has no linkUnitSize to round to" for n in map(str, config.get("linkThreshold") or {}) if n not in {str(k) for k in sizes}]
    if bad:
        raise HTTPException(status_code=400, detail="iterativeExpansion: " + "; ".join(bad) + ".")


def _solve_in_units(network: pypsa.Network, cfg: dict[str, Any], optimize_kwargs: dict[str, Any]) -> tuple[str, str]:
    """Round the grown lines and the named links to whole units, hold them there, and solve the dispatch once more.

    PyPSA's own rounding takes every line, also one that cannot expand, and every link of a carrier; the run asks for the expansion only, link by link.
    """
    held: list[tuple[Any, str, Any]] = []
    for frame, nominal, sizes, threshold in (
        (network.lines, "s_nom", dict.fromkeys(network.lines.index[network.lines["s_nom_extendable"].astype(bool)], cfg.get("lineUnitSize")), cfg.get("lineThreshold")),
        (network.links, "p_nom", cfg.get("linkUnitSize") or {}, cfg.get("linkThreshold") or {}),
    ):
        for name, size in sizes.items():
            if not size:
                continue
            share = threshold.get(name) if isinstance(threshold, dict) else threshold
            held.append((frame, nominal, (name, frame.at[name, nominal])))
            frame.at[name, nominal] = discretized_capacity(
                nom_opt=float(frame.at[name, f"{nominal}_opt"]), nom_max=float(frame.at[name, f"{nominal}_max"]), unit_size=float(size),
                threshold=ROUND_UP_FROM if share is None else float(share), fractional_last_unit_size=bool(cfg["fractionalLastUnitSize"]))
            frame.at[name, f"{nominal}_extendable"] = False
    status, condition = network.optimize(**optimize_kwargs)
    for frame, nominal, (name, before) in held:
        frame.at[name, nominal] = before
        frame.at[name, f"{nominal}_extendable"] = True
    return status, condition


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
    }
    status, condition = network.optimize.optimize_transmission_expansion_iteratively(
        **kwargs, **optimize_kwargs
    )
    if status == "ok" and (cfg.get("lineUnitSize") or cfg.get("linkUnitSize")):
        status, condition = _solve_in_units(network, cfg, optimize_kwargs)
    note = (
        "Iterative transmission expansion: "
        f"min_iterations={kwargs['min_iterations']}, msq_threshold={kwargs['msq_threshold']:g}, max_iterations={kwargs['max_iterations']}"
        + (f", line unit {float(cfg['lineUnitSize']):g} MVA" if cfg.get("lineUnitSize") else "")
        + "".join(f", {name} unit {float(size):g} MW" for name, size in (cfg.get("linkUnitSize") or {}).items())
        + "."
    )
    return str(status), str(condition), note
