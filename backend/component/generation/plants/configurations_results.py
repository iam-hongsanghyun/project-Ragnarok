r"""What a plant did in each of its configurations (:mod:`.configurations`), read from the stored series of a run.

Algorithm (``w_t`` hours of snapshot t; the variables of :mod:`.configurations_solve`):
    $$ H_k = \sum_t w_t z_{k,t}, \quad E_k = \sum_t w_t P_{k,t}, \quad B_k = \sum_t w_t (m_t F^0_k z_{k,t} + b_k P_{k,t}), \quad \bar\eta_k = E_k / B_k $$
    ASCII: hours[k] = sum w*z;  energy[k] = sum w*P;  fuel[k] = sum w*(m*F0*z + b*P);  mean efficiency[k] = energy[k] / fuel[k]

    A transition ``ab`` counts :math:`\sum_t y_{ab,t}` times, costs that times :math:`C_{ab}`, and has the output :math:`m_t Q_{ab}` and the fuel of the
    snapshots in which it is under way. The rows of the configurations and of the transitions add up to the plant: hours to the hours it was on, energy to
    its output, fuel to its Link. ``fuelBalanceErrorMwhTh`` is the difference for the fuel, reported and not assumed 0.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .configurations import OFF
from .configurations_solve import OUTPUT, Plan, Series, left_of_minimum, read, steps, under_way

TOL = 1e-6


class _Frames(dict[str, pd.DataFrame]):
    """The stored series of one Link as ``links_t`` would hold them, each read when asked for."""

    def __init__(self, run: Any, link: str) -> None:
        super().__init__()
        self.run, self.link = run, link

    def __contains__(self, attr: object) -> bool:
        return True  # a series that is not stored was 0 everywhere

    def __missing__(self, attr: str) -> pd.DataFrame:
        frame = self[attr] = pd.DataFrame({self.link: self.run.col(f"links-{attr}", self.link)})
        return frame


def _single(run: Any, plan: Plan, output: np.ndarray) -> Series:
    """The series of a plant with one configuration, which runs as a plain plant."""
    status = run.series.get("links-status")
    on = np.round(run.col("links-status", plan.link)) if status and plan.link in status[0] else (output > TOL).astype(float)
    before = np.concatenate([[on[0] if plan.start is None else float(plan.start != OFF)], on[:-1]]) if len(on) else on
    begin = {True: np.maximum(on - before, 0.0), False: np.maximum(before - on, 0.0)}
    return Series(output, [on], [output], [begin[m["from"] == OFF] for m in plan.moves])


def of_plant(run: Any, reg: dict[str, Any], output: np.ndarray, include_series: bool) -> dict[str, Any] | None:
    """The block ``configurations`` of a plant's results; ``None`` for a plant that states none. ``output``: MW of electricity by snapshot."""
    found, main = reg.get("configurations"), reg.get("main") or {}
    if not found or not main:
        return None
    plan = Plan(str(reg["plantId"]), str(main["name"]), str(reg.get("bus")), found)
    single = bool(found["plain"])
    stored = run.series.get(f"links-{OUTPUT}")
    used = single or bool(stored and plan.link in stored[0]) or (not np.any(np.abs(output) > TOL) and "links-status" in run.series)
    out: dict[str, Any] = {"used": used, "single": single, "capacityMw": plan.capacity, "start": plan.start or "free", "byConfiguration": [], "transitions": []}
    if not used:
        out["note"] = "This run had no on/off decisions for the plant, so its configurations were not used."
        return out
    s = _single(run, plan, output) if single else read(_Frames(run, plan.link), plan, slice(None))
    row = run.row("links", plan.link)
    raw_eta = row.get("efficiency")
    eta = 1.0 if raw_eta is None or raw_eta == "" else float(raw_eta)
    mc = float(row.get("marginal_cost") or 0.0)
    if eta == 0:
        if mc != 0:
            raise ValueError(f"Link '{plan.link}' has efficiency=0 with marginal_cost={mc:g}: cannot divide marginal_cost by 0.")
        own = 0.0
    else:
        own = mc / eta
    keep = np.ones(run.n) if single else left_of_minimum(run.network(), plan.link)[-run.n:]
    w, step = run.w, run.row_hours
    burnt = run.col("links-p0", plan.link)
    state = np.full(run.n, OFF, dtype=object)
    price = {m["name"]: own if m["vom"] is None else float(m["vom"]) for m in plan.modes}

    def line(name: dict[str, Any], hours: np.ndarray, power: np.ndarray, fuel: np.ndarray, vom: float) -> dict[str, Any]:
        energy, heat = float((w * power).sum()), float((w * fuel).sum())
        return {**name, "hours": float((w * hours).sum()), "generationMwh": energy, "fuelMwhTh": heat,
                "meanEfficiency": energy / heat if heat > TOL and energy > TOL else None, "variableOmCost": vom * energy}

    for k, m in enumerate(plan.modes):
        fuel = burnt if single else m["noLoadFuelMw"] * keep * s.on[k] + m["incrementalHeatRate"] * s.power[k]
        state[s.on[k] > 0.5] = m["name"]
        entry = line({"name": m["name"]}, s.on[k], s.power[k], fuel, price[m["name"]])
        out["byConfiguration"].append({**entry, "minMw": m["minMw"], "maxMw": m["maxMw"],
                                       "entries": float(sum(y.sum() for t, y in zip(plan.moves, s.switch) if t["to"] == m["name"]))})
    for t, y in zip(plan.moves, s.switch):
        time = steps(t["hours"], step)
        way = under_way(y, time)
        fuel = way * (keep * t["outputFuelMw"] + t["fuelMwhTh"] / (max(time, 1) * step))
        entry = line({"from": t["from"], "to": t["to"]}, way if time else np.zeros(run.n), way * keep * t["outputMw"], fuel, price[t["from"] if t["from"] != OFF else t["to"]])
        out["transitions"].append({**entry, "count": float(y.sum()), "cost": float(t["cost"] * y.sum())})
        if time:
            state[way > 0.5] = f"{t['from']} -> {t['to']}"
    rows = [*out["byConfiguration"], *out["transitions"]]
    out.update({
        "offHours": float(w.sum() - sum(r["hours"] for r in rows)), "starts": round(sum(r["count"] for r in out["transitions"] if r["from"] == OFF)),
        "transitionCount": float(sum(r["count"] for r in out["transitions"])), "transitionCost": float(sum(r["cost"] for r in out["transitions"])),
        "variableOmCost": float(sum(r["variableOmCost"] for r in rows)), "generationMwh": float((w * output).sum()), "fuelMwhTh": float((w * burnt).sum()),
        "fuelBalanceErrorMwhTh": float((w * burnt).sum() - sum(r["fuelMwhTh"] for r in rows)),
        "basis": "hours, energy and fuel of the snapshots in each configuration; a transition with a time has its own hours, and the fuel of one without a time "
                 "falls in the snapshot it happens; relaxed on/off decisions give shares of configurations"})
    out["meanEfficiency"] = out["generationMwh"] / out["fuelMwhTh"] if out["fuelMwhTh"] > TOL else None
    if include_series:
        out["series"] = {"snapshots": run.snapshots, "configuration": state.tolist(), "generationMw": output.tolist(), "fuelMw": burnt.tolist()}
    return out
