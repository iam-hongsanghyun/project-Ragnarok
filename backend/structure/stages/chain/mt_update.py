r"""Make the plans again while ST runs: MT over the rest of the run, from the state ST has reached.

Before a window that starts at :math:`t_0`, the run stops, MT is solved over :math:`[t_0, T]` and the plans from :math:`t_0` on are replaced. The
past stays as it is, and the windows after it follow the new plans. The setting ``mtUpdate`` says when; ``off`` leaves the run as it was.

Algorithm:
    What is left of a limit, and the start of a storage:

    $$ B' = \max\Big(0,\ B - \sum_{t < t_0} w_t \sum_g a_g\,p_{g,t}\Big), \qquad E'_{s,0} = E_{s,t_0} $$
    ASCII: B' = max(0, B - use before t0); E'[s,0] = E[s,t0]

    The new plan counts from the start of the limit again: :math:`\hat A(t) = \sum_{t' < t_0} w_{t'} \sum_g a_g\,p_{g,t'} + \hat A'(t)`,
    with :math:`\hat A'` the plan of the new MT.
    ASCII: A(t) = use before t0 + A'(t)

    Which outages the new MT sees, for a window that ends (with its look-ahead) at :math:`e`:

    $$ o'_{g,t} = \begin{cases} o_{g,t} & t < e \quad\text{(the outages this window sees)} \\ E[o_{g,t} \mid \text{state at } e] & t \ge e \end{cases} $$
    ASCII: out'[g,t] = out[g,t] for t < e, else the mean given the state at e (:func:`backend.app.outages.samples.expected_shares`)

    With the setting ``inflowScenarios``, the new MT is solved for each of them again: with the inflow of the model for :math:`t < e`, which this window sees,
    and that of the scenario after it (:mod:`.inflow_scenarios`).

    With ``sddp``, the stages count from :math:`t_0` again, and the cuts after it are replaced with the plans.

    ST itself knows no more than the first line, so the plan gives nothing away. The mean tends to the average loss, which MT used at first.

    With a day-ahead stage whose outages come as a surprise (:mod:`backend.run.engine.day_ahead`), ST knows only the outages that have begun, with their
    end. With :math:`h_\tau(t)` the mean of a unit that is up at :math:`\tau`, and :math:`n` equal units in the row:

    $$ o'_{g,t} = \Big(1 - \frac{|K|}{n}\Big) h_{t_0}(t) + \sum_{k \in K} \begin{cases} o_k & t < \bar t_k \\ h_{\bar t_k}(t)/n & t \ge \bar t_k \end{cases} $$
    ASCII: out' = (1 - |K|/n)*h(t; t0) + sum over K of (o[k] before its end tend[k], h(t; tend[k])/n after it)

    :math:`K`: outages that began before :math:`t_0` and last beyond it, :math:`o_k`: their share of the row, :math:`\bar t_k`: their end.

    With ``deviation``, the plan is made again when one of these is above its setting:

    $$ 100\,\frac{|A_k(t_0) - \hat A_k(t_0)|}{\max_t |\hat A_k(t)|}, \qquad
       100\,\frac{\big|\sum_g \bar P_g\,\overline{(o_{g,t} - \hat o_{g,t})}\big|}{\max_t D_t} $$
    ASCII: 100*|use or level - plan| / largest value of the plan; 100*|sum_g P[g] * mean over the window of (out - out assumed)| / peak load

    :math:`w_t`: length of a snapshot (h), :math:`a_g`: use per MWh (1 or tCO2/MWh), :math:`p`: output (MW), :math:`B`: limit (MWh or tCO2),
    :math:`E`: stored energy (MWh), :math:`o`: share of a row that is out (per unit), :math:`\hat o`: the share the plan in force assumed,
    :math:`\bar P`: capacity (MW), :math:`D`: load (MW), :math:`A_k`: use of a limit or level of a storage, :math:`\hat A_k`: its plan.

A module that keeps limits of its own (flexible demand, fuel contracts) hands over what they have used under ``paths.STATE_HAND_OVER`` and reads it
in the new MT with ``paths.handed_over``; the names and the content are the module's.

A limit whose rest fits into one window gets no new plan, nor does a new MT without a solution: the old plan then stays, and the run says so.
"""
from __future__ import annotations

import itertools
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry import module_hooks as mh
from backend.app.hook_registry.table import use as from_table
from backend.app.outages import maintenance_schedule, samples
from backend.run.engine import plan_paths as paths
from backend.structure.stages.chain import water_cuts

from . import stages

period_budgets = from_table("limits.period_budgets")
META_RUN_HOURS = from_table("constraints.META_RUN_HOURS")
solve_progress = from_table("progress.solve_progress")
day_ahead_config = from_table("engine.day_ahead_config")
run_times = from_table("network_engine.run_times")
outages = from_table("outages_app.units")

#: Result key: every time the plans were made again.
UPDATES_KEY = "chainUpdates"
#: ``RunContext.state`` key of the same list while the run goes on.
STATE_KEY = "chain_mt_updates"
#: The mean of an outage counts as the average loss once it is this close to it (share of the row).
_SETTLED = 1e-4
_log = logging.getLogger("pypsa_gui.chain")


@dataclass
class _Updates:
    """What one rolling run has to know to make its plans again."""

    ctx: mh.RunContext
    settings: paths.Settings
    done: list[dict[str, Any]]
    last: int = 0  # window whose start the plan in force was made for
    units: list[samples.Unit] = field(default_factory=list)  # that can fail, when the run obeys an outage sample
    events: dict[tuple[str, str], list[maintenance_schedule.Outage]] = field(default_factory=dict)
    out: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))  # (units, snapshots): what the sample takes out
    assumed: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))  # the same, as the plan in force has it
    capacity: np.ndarray = field(default_factory=lambda: np.zeros(0))  # MW
    peak: float = 0.0  # MW
    surprise: bool = False  # outages are not known before they begin

    def __post_init__(self) -> None:
        n = self.ctx.network
        sample = self.ctx.options.get(samples.OPTION_KEY)
        load = n.get_switchable_as_dense("Load", "p_set").sum(axis=1)
        two_stages = day_ahead_config.parse(self.ctx.options.get(day_ahead_config.OPTION_KEY))
        self.surprise = two_stages.enabled and two_stages.surprise_outages
        self.peak = float(load.max()) if len(load) else 0.0
        if sample is None or int(sample) == samples.AVERAGE:
            return
        self.units = [
            u for u in outages.units(self.ctx.model or {}) if u.fails and u.name in n.components[u.component].static.index
        ]
        self.events = samples.read(self.ctx.model or {}, int(sample))
        none = np.zeros(len(n.snapshots))
        rows = [self.events.get((u.component, u.name)) for u in self.units]
        self.out = np.array([maintenance_schedule.out_share(r, n.snapshots) if r else none for r in rows]).reshape(len(self.units), len(none))
        self.assumed = np.tile(np.array([[u.mean_out] for u in self.units]).reshape(-1, 1), (1, len(none)))
        self.capacity = np.array([float(n.components[u.component].static.at[u.name, "p_nom"]) for u in self.units])

    def before_window(self, i: int, start: int, solve_end: int) -> None:
        """Make the plans again when it is time to. ``i``: the window that comes, from snapshot ``start`` to ``solve_end``."""
        n, plans = self.ctx.network, self.ctx.state.get(paths.STATE_PLANS) or {}
        if len(n.snapshots) - start < 2 or (solve_end == len(n.snapshots) and all(kind == paths.LIMIT or p.method == paths.CUTS for (kind, _), p in plans.items())):
            return  # nothing after the window to plan for; what is left of a limit is the window's own then
        used = {
            b.name: period_budgets.used_so_far(n, b, start)
            for b in (self.ctx.state.get(period_budgets.STATE_BUDGETS) or {}).values() if (paths.LIMIT, b.name) in plans
        } | {name: use(start) for name, use in (self.ctx.state.get(paths.STATE_USE) or {}).items() if (paths.LIMIT, name) in plans}
        reason = self._reason(i, start, solve_end, plans, used)
        if reason is None:
            return
        now, began = n.snapshots[start], time.perf_counter()
        entry: dict[str, Any] = {"window": i + 1, "time": str(now), "reason": reason, "plans": [], "seconds": 0.0, "problem": None}
        self.last = i  # also when it fails: the next try is after as many windows
        try:
            with solve_progress.aside("plans made again"):
                made, assumed = self._solve(start, solve_end)
            rows, cuts = made["rows"], self.ctx.state.get(paths.STATE_CUTS)
            if cuts is not None:
                new = water_cuts.read({water_cuts.SHEET: made.get("cuts") or []})
                if new is None:
                    raise ValueError("the new MT made no cuts")
                cuts.renew(now, new)
            for (kind, name), plan in plans.items():
                own = [r for r in rows if (r["kind"], r["name"]) == (kind, name)]
                if own:
                    plan.renew(now, own, used.get(name, 0.0) if kind == paths.LIMIT else 0.0)
                    entry["plans"].append(name)
            self.assumed = assumed
        except Exception as exc:  # noqa: BLE001 - ST can go on with the plan it has
            _log.warning("The plans could not be made again before window %s", i + 1, exc_info=True)
            entry["problem"] = str(getattr(exc, "detail", None) or exc)
        entry["seconds"] = round(time.perf_counter() - began, 3)
        self.done.append(entry)

    def _reason(
        self, i: int, start: int, solve_end: int, plans: dict[tuple[str, str], paths.Path], used: dict[str, float],
    ) -> str | None:
        """Why the plans are made again before window ``i``; ``None`` = they stay."""
        s, n = self.settings, self.ctx.network
        if s.mt_update in ("every", "both") and i - self.last >= s.mt_update_windows:
            return f"every {s.mt_update_windows:g} window(s)"
        if s.mt_update not in ("deviation", "both"):
            return None
        now = n.snapshots[start]
        for (kind, name), plan in plans.items():
            if now >= pd.Timestamp(int(plan.times[-1])):
                continue  # its period is over
            seen, largest = used[name] if kind == paths.LIMIT else _level(n, name), float(np.abs(plan.values).max())
            away = 100.0 * abs(seen - plan.value(now)) / largest if largest else 0.0
            if away > s.mt_update_pct:
                return f"{name} was {away:.3g} % of its largest value away from the plan"
        if self.units and self.peak > 0:
            here = slice(start, solve_end)
            hours = n.snapshot_weightings["generators"].to_numpy(dtype=float)[here]
            now_out = self._out_after(start) if self.surprise else self.out
            more = float(self.capacity @ (now_out - self.assumed)[:, here] @ hours / hours.sum())
            if 100.0 * abs(more) / self.peak > s.mt_update_out_pct:
                return f"{abs(more):,.6g} MW {'more' if more > 0 else 'less'} out in this window than the plan assumed"
        return None

    def _solve(self, start: int, solve_end: int) -> tuple[dict[str, Any], np.ndarray]:
        """MT from snapshot ``start`` to the end: ``(what it made, outages it assumed)``."""
        ctx, n = self.ctx, self.ctx.network
        if ctx.solve_other is None:
            raise ValueError("this run cannot solve another one")
        first = int(ctx.options.get("snapshotStart") or 0) + start
        if run_times(ctx.model or {}, {"snapshotStart": first, "snapshotEnd": first + 1})[0] != n.snapshots[start]:
            raise ValueError("the snapshots of the run are not those of the model")
        budgets = (ctx.state.get(period_budgets.STATE_BUDGETS) or {}).values()
        state = {
            "left": {period_budgets.key_of(b): max(0.0, b.value - period_budgets.used_so_far(n, b, start)) for b in budgets},
            "levels": {
                c: {str(k): float(v) for k, v in frame[column].items()}
                for c, frame, column in (("storage_units", n.storage_units, "state_of_charge_initial"), ("stores", n.stores, "e_initial"))
            },
            "seenTo": paths.end_instants(n.snapshots)[solve_end - 1].isoformat(),
            "runHours": float(n.snapshot_weightings["generators"].sum()),
            "modules": {name: made(start) for name, made in (ctx.state.get(paths.STATE_HAND_OVER) or {}).items()},
        }
        model, options = dict(ctx.model or {}), {k: v for k, v in ctx.options.items() if k != "chainRun"}
        assumed = self.assumed
        if self.units:
            rows, assumed = self._expected(start, solve_end)
            model[samples.SHEET], options[samples.OPTION_KEY] = rows, samples.AVERAGE
        data = stages.prepare({"model": model, "scenario": ctx.scenario, "options": {
            **options, "snapshotStart": first, "snapshotEnd": first + len(n.snapshots) - start, stages.OPTION_KEY: {"kind": stages.KIND, "state": state},
        }})
        return ctx.solve_other(data["model"], ctx.scenario, data["options"])[stages.PAYLOAD_KEY], assumed

    def _expected(self, start: int, solve_end: int) -> tuple[list[dict[str, Any]], np.ndarray]:
        """The outages the new MT sees, as rows of the sheet and as shares on the run's snapshots."""
        n = self.ctx.network
        begins, ends = n.snapshots, paths.end_instants(n.snapshots)
        if self.surprise:
            fails, assumed = {(u.component, u.name) for u in self.units}, self._out_after(start)
            rows = [
                {"sample": samples.AVERAGE, "component": o.component, "name": o.name, "start": o.start.isoformat(), "end": o.end.isoformat(), "share_out": o.share}
                for key, found in self.events.items() if key not in fails for o in _begun(found, begins[start])
            ]
            return rows + self._mean_rows(assumed[:, start:], start), assumed
        seen_to = ends[solve_end - 1]
        rows = [
            {"sample": samples.AVERAGE, "component": o.component, "name": o.name, "start": o.start.isoformat(), "end": min(o.end, seen_to).isoformat(), "share_out": o.share}
            for found in self.events.values() for o in found if o.start is not None and o.end is not None and o.start < seen_to and o.end > begins[start]
        ]
        assumed = self.out.copy()
        later = begins[solve_end:]
        if not len(later):
            return rows, assumed
        hours = np.asarray((ends[solve_end:] - later) / pd.Timedelta(hours=1), dtype=float)
        after = samples.expected_shares(self.units, samples.states_at(self.units, self.events, begins[solve_end - 1]), hours)
        assumed[:, solve_end:] = after
        return rows + self._mean_rows(after, solve_end), assumed

    def _out_after(self, start: int) -> np.ndarray:
        """Share of each row that is out from snapshot ``start`` on, as far as it is known there: the outages that have begun, and the mean of the rest."""
        begins, ends = self.ctx.network.snapshots, paths.end_instants(self.ctx.network.snapshots)
        hours = np.asarray((ends - begins) / pd.Timedelta(hours=1), dtype=float)
        out = np.zeros_like(self.out)
        for i, u in enumerate(self.units):
            def mean(first: int, u: samples.Unit = u) -> np.ndarray:
                """Of a unit that is up at ``first``."""
                line = np.zeros(len(hours))
                line[first:] = samples.expected_shares([u], np.array([[1.0, 0.0, 0.0]]), hours[first:])[0]
                return line

            begun = _begun(self.events.get((u.component, u.name), []), begins[start])
            out[i] = max(0.0, 1.0 - len(begun) / u.count) * mean(start)
            for o in begun:
                back = int(begins.searchsorted(o.end))
                out[i] += maintenance_schedule.out_share([o], begins) + mean(back) / u.count
        return np.clip(out, 0.0, 1.0)

    def _mean_rows(self, after: np.ndarray, first: int) -> list[dict[str, Any]]:
        """``after`` (units, snapshots from ``first`` on) as rows of the outage sheet, one per block of the MT."""
        n, rows = self.ctx.network, []
        later, ends = n.snapshots[first:], paths.end_instants(n.snapshots)[first:]
        hours = np.asarray((ends - later) / pd.Timedelta(hours=1), dtype=float)
        block = np.asarray((later - later[0]) / pd.Timedelta(hours=self.settings.step_hours), dtype=int)
        edges = [0, *(np.flatnonzero(np.diff(block)) + 1), len(later)]
        for u, line in zip(self.units, after):
            moving = np.flatnonzero(np.abs(line - u.mean_out) > _SETTLED)
            settled = int(moving[-1]) + 1 if len(moving) else 0
            parts = [(a, b) for a, b in itertools.pairwise(edges) if a < settled]
            rest = parts[-1][1] if parts else 0
            for a, b in [*parts, *([(rest, len(later))] if rest < len(later) else [])]:
                share = float(line[a:b] @ hours[a:b] / hours[a:b].sum()) if a < settled else u.mean_out
                if share > 0:
                    rows.append({"sample": samples.AVERAGE, "component": u.component, "name": u.name, "start": later[a].isoformat(),
                                 "end": ends[b - 1].isoformat(), "share_out": min(share, 1.0)})
        return rows


def _begun(events: list[maintenance_schedule.Outage], at: pd.Timestamp) -> list[maintenance_schedule.Outage]:
    """The dated outages that began before ``at`` and go on at ``at``."""
    return [o for o in events if o.start is not None and o.end is not None and o.start < at < o.end]


def _level(n: Any, name: str) -> float:
    """Energy in a storage unit or store at the start of the coming window (MWh)."""
    return float(n.storage_units.at[name, "state_of_charge_initial"] if name in n.storage_units.index else n.stores.at[name, "e_initial"])


def watch(ctx: mh.RunContext, settings: paths.Settings) -> None:
    """Let a rolling run that follows plans make them again, when the setting asks for it."""
    if settings.mt_update == "off":
        return
    updates = _Updates(ctx, settings, ctx.state.setdefault(STATE_KEY, []))
    ctx.state[paths.STATE_BEFORE_WINDOW] = updates.before_window


def note(done: list[dict[str, Any]]) -> str:
    """The updates of a run as a run note."""
    made = [u for u in done if u["problem"] is None]
    text = f"MT plans made again {len(made)} time(s) during the run"
    if made:
        text += ": " + "; ".join(f"before window {u['window']} ({u['time']}; {u['reason']})" for u in made)
    failed = [u for u in done if u["problem"]]
    if failed:
        text += f". It failed {len(failed)} time(s), and the plan before it stayed: " + "; ".join(f"window {u['window']}: {u['problem']}" for u in failed)
    return text.rstrip(".") + "."


def _start_from_state(ctx: mh.RunContext) -> None:
    """Constraints hook, before every other: the MT run of an update starts where ST is, with what is left of the limits."""
    state = (stages.of(ctx.options) or {}).get("state")
    n = ctx.network
    if not state or n is None:
        return
    for frame, column, component in ((n.storage_units, "state_of_charge_initial", "storage_units"), (n.stores, "e_initial", "stores")):
        for name, level in state["levels"][component].items():
            if name in frame.index:
                frame.loc[name, column] = level
    n.meta[period_budgets.META_LEFT] = state["left"]
    n.meta[META_RUN_HOURS] = state["runHours"]


mh.register("constraints", "chain-mt-from-state", _start_from_state, module="chain", order=5)
