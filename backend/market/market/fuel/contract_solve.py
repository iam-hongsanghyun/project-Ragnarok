r"""Fuel contracts (:mod:`.contracts`) in the solve: how much fuel comes from each contract, what stays unused, and the figures afterwards.

``marginal_cost`` prices all fuel at the market price. A contract replaces that price for the fuel it delivers.

Algorithm:
    $$ \min\ \dots + \sum_{k,t} w_t \omega_t (c_k + r_k - \pi_t)\, q_{k,t} + \sum_{k,Y} \omega_Y\, c^u_k\, u_{k,Y} $$
    $$ \sum_{k \in f} q_{k,t} \le \sum_g \frac{p_{g,t}}{\eta_{g,t}}, \qquad \sum_{t \in Y} w_t q_{k,t} \le Q_k \frac{H_Y}{8760}, \qquad
       u_{k,Y} \ge T_k \frac{H_Y}{8760} - \sum_{t \in Y} w_t q_{k,t} $$
    ASCII: objective += sum w*omega*(c + r - pi)*q + sum omega*cu*u;  sum_k q <= fuel burnt (== when beyond is none);
           sum_Y w*q <= Q*H/8760;   u >= T*H/8760 - sum_Y w*q;   q, u >= 0

    q: fuel from contract k (MW of fuel); u: unused take-or-pay quantity (MWh); pi: market price, c: contract price, r: transport, cu: price of
    unused fuel (currency per MWh of fuel); Q: most per year, T: take-or-pay (MWh of fuel per year); p / eta: fuel burnt by unit g (MW);
    w: snapshot weight (h); omega: objective weight of the investment period (1 outside pathways); H_Y: hours of the run in year Y.

Rolling windows: each window gets what is left of Q and T, times its hours over the hours left in the year, so the year as a whole keeps both. A
real-time
interval uses what its day-ahead window has left (:class:`backend.run.engine.rolling.Share`). A window that follows a plan of the MT stage
(:mod:`backend.run.engine.plan_paths`, names ``<contract> maximum <year>`` and ``<contract> take <year>``)
is guided by the plan's price instead, and may still never pass Q. The payment is computed once, from what the whole year used.
"""
from __future__ import annotations

import functools
import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from fastapi import HTTPException

from backend.app.hook_registry.table import use as from_table
from backend.run.engine import plan_paths as chain_paths

from .contracts import NONE, SHEET, Term, fuel_use
from .plan import FuelPlan

mh = from_table("hook_registry.module_hooks")
chain_settings = None
with mh.part_may_be_absent():
    chain_settings = from_table("chain.settings")
STATE_COSTS = from_table("engine.STATE_COSTS")
STATE_KEEP = from_table("engine.STATE_KEEP")
share_of = from_table("engine.share_of")
use_on = from_table("utils.use_on")
window_share = from_table("utils.window_share")

UNIT = "MWh_fuel"
#: Name under which the chain hands the state of the contracts to a new MT over the rest of a rolling run.
HAND_OVER = "fuel-contracts"
TAKE = "fuel_contract_take"
_MAX, _DUTY = "fuel_contract_max_", "fuel_contract_duty_"
DEFINITION = (
    "Quantities in MWh of fuel. Each row is one contract in one year of the run (one modelled year of an investment period, without its objective weight). "
    "Unused fuel is paid for once, from what the whole year used. Costs of single units and companies keep the market price of the fuel; the cost breakdown "
    "has the difference as its own line."
)


class ContractRun:
    """The contracts of one run. ``n.model`` holds the last window only, so its solution is kept when the next one is built and at the end."""

    def __init__(self, network: Any, plan: FuelPlan, terms: list[Term]) -> None:
        self.n, self.plan, self.terms = network, plan, terms
        self.names = list(dict.fromkeys(t.contract.name for t in terms))
        self.carriers = list(dict.fromkeys(t.contract.carrier for t in terms))
        self.taken = np.zeros((len(network.snapshots), len(self.names)))  # MW of fuel
        self.planned = np.zeros_like(self.taken)  # the same, as a day-ahead stage planned it
        self.hours = network.snapshot_weightings["generators"].to_numpy(dtype=float)
        self.paths: dict[tuple[int, str], chain_paths.Path] = {}
        self._open: tuple[Any, np.ndarray] | None = None
        self._duals: dict[int, dict[str, float]] = {}  # first row of a window -> dual by constraint; a window solved again replaces its own
        self._ends: dict[int, int] = {}

    # ── the solution, window by window ───────────────────────────────────────

    def collect(self) -> None:
        if self._open is None:
            return
        (model, rows), self._open = self._open, None
        try:
            found = np.asarray(model.variables[TAKE].solution.transpose("snapshot", "contract"), dtype=float)
        except Exception:  # noqa: BLE001 - a window without a solution leaves nothing
            return
        if not np.isfinite(found).all():
            return
        self.taken[rows] = np.maximum(found, 0.0)
        first = int(rows[0])
        self._ends[first] = int(rows[-1])
        self._duals.pop(first, None)
        if not (len(model.binaries) or len(model.integers)):  # an integer problem has no prices
            self._duals[first] = {}
            for i in range(len(self.terms)):
                for name in (f"{_MAX}{i}", f"{_DUTY}{i}"):
                    values = [float(model.constraints[c].dual) for c in (name, f"{name}-path") if c in model.constraints]
                    if values and math.isfinite(sum(values)):
                        self._duals[first][name] = sum(values)

    def keep_plan(self, first: int, end: int) -> None:
        """After a day-ahead solve, before real time puts its own quantities in place of these."""
        self.collect()
        self.planned[first:end] = self.taken[first:end]

    def _column(self, i: int) -> np.ndarray:
        return self.taken[:, self.names.index(self.terms[i].contract.name)]

    def used(self, i: int, before: int | None = None, within: np.ndarray | None = None) -> float:
        """MWh the contract delivered in its year, up to the row ``before``, on the rows ``within`` (bool)."""
        keep = self.terms[i].rows.copy()
        if within is not None:
            keep &= within
        if before is not None:
            keep[before:] = False
        name = self.terms[i].contract.name
        return use_on(pd.DataFrame({name: self._column(i)}), pd.Series(1.0, index=[name]), self.hours, keep)

    def _used_before(self, i: int, row: int) -> float:
        self.collect()
        return self.used(i, row)

    def left(self, row: int) -> dict[str, float]:
        """What is left of each maximum and duty before the snapshot ``row`` (MWh of fuel), by its name in plans."""
        self.collect()
        return {
            t.label(what): max(0.0, total - self.used(i, row))
            for i, t in enumerate(self.terms) for what, total in (("maximum", t.quantity), ("take", t.take or None)) if total is not None
        }

    # ── the problem ──────────────────────────────────────────────────────────

    def contribute(self, n: Any, snapshots: Any) -> None:
        self.collect()
        m, rows = n.model, n.snapshots.get_indexer(snapshots)
        self._open = (m, rows)
        index = n.snapshots[rows]
        columns = pd.Index(self.names, name="contract")
        cost, allowed = np.zeros((len(rows), len(columns))), np.zeros((len(rows), len(columns)))
        market = self._market().iloc[rows]
        for t in self.terms:
            j, inside = self.names.index(t.contract.name), t.rows[rows]
            allowed[inside, j] = np.inf
            cost[inside, j] = t.contract.price + t.contract.transport - market[t.contract.carrier].to_numpy()[inside]
        cost *= self._weights()[rows][:, None]
        q = m.add_variables(lower=self._array(np.zeros_like(allowed), index, columns), upper=self._array(allowed, index, columns), name=TAKE)
        extra = (q * self._array(cost, index, columns)).sum()
        for f, carrier in enumerate(self.carriers):
            self._balance(m, q, f, carrier, rows, index)
        for i, t in enumerate(self.terms):
            if not t.rows[rows].any():
                continue
            use = (q.sel(contract=t.contract.name, drop=True) * self._array(self.hours[rows] * t.rows[rows], index)).sum()
            unused = self._quantities(n, i, use, rows)
            if unused is not None:
                extra = extra + self._omega(t) * t.contract.unused_price * unused
        m.objective.expression = m.objective.expression + extra

    @staticmethod
    def _array(values: np.ndarray, index: pd.Index, columns: pd.Index | None = None) -> xr.DataArray:
        coords: dict[str, Any] = {"snapshot": index}
        if columns is not None:
            coords[columns.name] = columns
        return xr.DataArray(values, coords=coords, dims=tuple(coords))

    def _balance(self, m: Any, q: Any, f: int, carrier: str, rows: np.ndarray, index: pd.Index) -> None:
        """Contracted fuel is fuel that is burnt; without a spot market it is all of it."""
        balance = 1.0 * q.sel(contract=[c for c in self.names if any(t.contract.name == c and t.contract.carrier == carrier for t in self.terms)]).sum("contract")
        rates = fuel_use(self.plan, carrier)
        for component, variable in (("Generator", "Generator-p"), ("Link", "Link-p")):
            if variable not in m.variables:
                continue
            p = m[variable]
            dim = next(d for d in p.dims if d != "snapshot")
            units = [u for c, u in rates if c == component and u in p.indexes[dim]]
            if units:
                rate = np.column_stack([rates[component, u].to_numpy(dtype=float)[rows] for u in units])
                balance = balance - (p.sel({dim: units}) * self._array(rate, index, pd.Index(units, name=dim))).sum(dim)
        m.add_constraints(balance <= 0, name=f"fuel_contract_burn_{f}")
        closed = np.zeros(len(rows), dtype=bool)
        for t in self.terms:
            if t.contract.carrier == carrier and t.contract.beyond == NONE:
                closed |= t.rows[rows]
        if closed.any():
            m.add_constraints(balance.isel(snapshot=np.flatnonzero(closed)) >= 0, name=f"fuel_contract_only_{f}")

    def _quantities(self, n: Any, i: int, use: Any, rows: np.ndarray) -> Any | None:
        """The maximum and the take-or-pay duty of one term in this window. Returns the variable of the unused fuel, if it has one."""
        t, m, first = self.terms[i], n.model, int(rows[0])
        window = share_of(n, n.snapshots[rows])
        share, before = window_share(self.hours * t.rows, window.rows, slice(window.first, None)), self.used(i, first)
        if share is None:
            return None
        used, known = self.used(i, window.first), self.used(i, within=window.known)
        closes = not t.rows[int(rows[-1]) + 1:].any()
        end = None if not self.paths else chain_paths.end_instants(n.snapshots)[int(rows[-1])]
        plan = self.paths.get((i, "maximum"))
        if t.quantity is not None and plan is not None:
            rate = max((float(r.max()) for r in fuel_use(self.plan, t.contract.carrier).values()), default=0.0)
            cap = chain_paths.price_cap(n, rate, self.cap_share) if t.contract.beyond == NONE else math.inf  # with a spot market no load is at stake
            chain_paths.apply_limit_path(n, plan, use, sense="<=", total=t.quantity, used=before, end=end, closes=closes, cap=cap, name=f"{_MAX}{i}")
        elif t.quantity is not None:
            m.add_constraints(use <= max(max(t.quantity - used, 0.0) * share - known, 0.0), name=f"{_MAX}{i}")
        if not t.take:
            return None
        unused = m.add_variables(lower=0.0, name=f"fuel_contract_unused_{i}")
        plan = self.paths.get((i, "take"))
        if plan is None or closes:
            m.add_constraints(use + unused >= (t.take - used) * share - known, name=f"{_DUTY}{i}")
        else:  # guided by the plan; ``unused`` lets a plan with method hard be missed at the price of the contract
            chain_paths.apply_limit_path(n, plan, use + unused if plan.method == "hard" else use, sense=">=", total=t.take, used=before, end=end,
                                         closes=False, cap=math.inf, name=f"{_DUTY}{i}")
        return unused

    # ── plans of the chain ───────────────────────────────────────────────────

    cap_share: float = chain_paths.Settings.price_cap_share

    def follow(self, ctx: Any) -> None:
        """Take the plans of a rolling run that name a quantity of a contract."""
        settings = chain_settings.of_run(ctx.options) if chain_settings is not None else chain_paths.Settings()
        self.cap_share = settings.price_cap_share
        named = {t.label(what): (i, what, total) for i, t in enumerate(self.terms) for what, total in (("maximum", t.quantity), ("take", t.take or None)) if total is not None}
        ctx.state.setdefault(chain_paths.STATE_OTHER_LIMITS, set()).update(named)
        if not getattr(ctx.rolling, "enabled", False):
            return
        ends = chain_paths.end_instants(self.n.snapshots) if isinstance(self.n.snapshots, pd.DatetimeIndex) else None
        for plan in chain_paths.read_paths(ctx.model, chain_paths.LIMIT, settings):
            if plan.name not in named or ends is None:
                continue
            i, what, total = named[plan.name]
            rows = np.flatnonzero(self.terms[i].rows)
            plan = chain_paths.check_limit(plan, sense="<=" if what == "maximum" else ">=", total=total, unit=UNIT,
                                           start=self.n.snapshots[rows[0]], end=self._year_end(i, ends))
            self.paths[i, what] = plan
            ctx.state.setdefault(chain_paths.STATE_PLANS, {})[plan.kind, plan.name] = plan
            ctx.state.setdefault(chain_paths.STATE_USE, {})[plan.name] = functools.partial(self._used_before, i)
            ctx.state.setdefault("chain_path_deviations", []).append(functools.partial(self._deviation, i=i, plan=plan, ends=ends))
        alone = [name for name, (i, what, _) in named.items() if (i, what) not in self.paths]
        if alone:
            ctx.notes.append(f"Fuel contracts in rolling windows without a chain plan ({', '.join(alone)}): every window gets its hours' share of what is left. "
                             "The year keeps its quantity, but contract fuel can stay unused when fuel is burnt unevenly over the year. A chain plan divides it by need.")

    def _year_end(self, i: int, ends: pd.DatetimeIndex) -> pd.Timestamp:
        year = self.terms[i].year
        return ends[-1] if year is None else min(ends[-1], pd.Timestamp(year=year + 1, month=1, day=1))

    def _deviation(self, net: Any, rows: int, *, i: int, plan: chain_paths.Path, ends: pd.DatetimeIndex) -> dict[str, Any]:
        self.collect()
        inside = np.flatnonzero(self.terms[i].rows[:rows])
        used = (self._column(i) * self.hours)[inside].cumsum()
        return chain_paths.deviation(plan, pd.Series(used, index=ends[inside]), UNIT)

    def plan_rows(self, stage: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
        """``(plan rows, what gets no plan and why)`` of an MT run."""
        self.collect()
        start, end = pd.Timestamp(stage["runStart"]), pd.Timestamp(stage["runEnd"])
        duals = next(iter(self._duals.values()), {})
        rows: list[dict[str, Any]] = []
        left_out = []
        for i, t in enumerate(self.terms):
            lo = start if t.year is None else max(start, pd.Timestamp(year=t.year, month=1, day=1))
            hi = end if t.year is None else min(end, pd.Timestamp(year=t.year + 1, month=1, day=1))
            used = self.used(i)
            for what, name, total in (("maximum", f"{_MAX}{i}", t.quantity), ("take", f"{_DUTY}{i}", t.take or None)):
                if total is None:
                    continue
                if t.year is not None and (hi - lo) / pd.Timedelta(hours=1) <= stage["windowHours"]:
                    left_out.append(f"{t.label(what)}: its year fits into one rolling window, which keeps the quantity by itself")
                    continue
                # A duty that the best plan leaves partly unused is planned as it is used, not up to a quantity it does not reach.
                sense = "<=" if what == "maximum" else ">=" if used >= total else "=="
                worth = abs(duals.get(name, 0.0))
                rows += from_table("chain.handoff").use_path_rows(self.n, t.label(what), np.where(t.rows, self._column(i), 0.0), used if sense == "==" else total,
                                              worth if sense == ">=" else -worth, sense=sense, unit=UNIT, start=lo, end=hi)
        return rows, left_out

    # ── the figures ──────────────────────────────────────────────────────────

    def _market(self) -> pd.DataFrame:
        return self.plan.prices.frame[self.carriers].fillna(0.0)

    def _omega(self, t: Term) -> float:
        return float(self.n.investment_period_weightings["objective"][t.year]) if isinstance(self.n.snapshots, pd.MultiIndex) else 1.0

    def _weights(self) -> np.ndarray:
        emission_charges = from_table("emission_charges.package")

        return emission_charges.objective_weights(self.n, self.n.snapshots, multi_invest=isinstance(self.n.snapshots, pd.MultiIndex)).to_numpy()

    def _solved_rows(self) -> int:
        committed = (self.n.meta or {}).get("ragnarok_rolling_committed") if isinstance(self.n.meta, dict) else None
        return len(self.hours) if committed is None else int(committed)

    def results(self) -> dict[str, Any]:
        """The result block ``fuelContracts``."""
        self.collect()
        solved = np.arange(len(self.hours)) < self._solved_rows()
        cost_hours, market = self.n.snapshot_weightings["objective"].to_numpy(dtype=float), self._market()
        contracts, by_fuel = [], {}
        for i, t in enumerate(self.terms):
            c, keep = t.contract, t.rows & solved
            part = float(self.hours[keep].sum()) / float(self.hours[t.rows].sum()) if self.hours[t.rows].sum() > 0 else 0.0
            most, duty = None if t.quantity is None else t.quantity * part, t.take * part
            q = np.where(keep, self._column(i), 0.0)
            taken, priced = float(q @ self.hours), float(q @ cost_hours)
            unused = max(0.0, duty - taken)
            unused = 0.0 if unused <= 1e-6 * duty else unused
            row = {
                "name": c.name, "carrier": c.carrier, "year": t.year, "price": c.price, "transportPrice": c.transport, "unusedPrice": c.unused_price if t.take else None,
                "beyond": c.beyond, "quantity": most, "takeOrPay": duty or None, "taken": taken, "unused": unused,
                "fuelCost": priced * c.price, "transportCost": priced * c.transport, "takeOrPayCost": unused * c.unused_price,
                "binding": most is not None and taken >= most * (1 - 1e-6) - 1e-9,
                **self._price(i, _MAX, "shadowPrice", -1.0, most is not None), **self._price(i, _DUTY, "takePrice", 1.0, bool(duty)),
            }
            row["cost"] = row["fuelCost"] + row["transportCost"] + row["takeOrPayCost"]
            contracts.append(row)
            by_fuel.setdefault((c.carrier, t.year), []).append((row, q, float((q * market[c.carrier].to_numpy()) @ cost_hours)))
        fuels = []
        for (carrier, year), rows in by_fuel.items():
            keep = next(t.rows for t in self.terms if t.contract.carrier == carrier and t.year == year) & solved
            burnt = np.where(keep, self._burn(carrier), 0.0)
            total, at_market = float(burnt @ self.hours), float((burnt * market[carrier].to_numpy()) @ cost_hours)
            from_contracts = sum(r["taken"] for r, _, _ in rows)
            spot_cost = at_market - sum(v for _, _, v in rows)
            cost = spot_cost + sum(r["cost"] for r, _, _ in rows)
            fuels.append({
                "carrier": carrier, "year": year, "burnt": total, "fromContracts": from_contracts, "spot": max(0.0, total - from_contracts), "spotCost": spot_cost,
                "contractCost": sum(r["fuelCost"] + r["transportCost"] for r, _, _ in rows), "takeOrPayCost": sum(r["takeOrPayCost"] for r, _, _ in rows),
                "cost": cost, "atMarketPrice": at_market, "averagePrice": cost / total if total > 1e-9 else None,
            })
        return {"definition": DEFINITION, "contracts": contracts, "fuels": fuels, "complete": bool(solved.all())}

    def _price(self, i: int, kind: str, key: str, sign: float, stated: bool) -> dict[str, Any]:
        """The price of one quantity: one number when the run has one, else the prices by window."""
        omega = self._omega(self.terms[i])
        found = [] if not stated else [
            {"start": str(self.n.snapshots[a]), "end": str(self.n.snapshots[self._ends[a]]), "price": sign * d[f"{kind}{i}"] / omega + 0.0}
            for a, d in sorted(self._duals.items()) if f"{kind}{i}" in d
        ]
        return {key: found[0]["price"] if len(found) == 1 else None, f"{key}Windows": found if len(found) > 1 else []}

    def _burn(self, carrier: str) -> np.ndarray:
        """Fuel burnt per snapshot (MW of fuel), from the dispatch."""
        out = np.zeros(len(self.hours))
        for (component, unit), rate in fuel_use(self.plan, carrier).items():
            flow = self.n.generators_t.p if component == "Generator" else self.n.links_t.p0
            if unit in flow.columns:
                out += flow[unit].reindex(self.n.snapshots).fillna(0.0).to_numpy(dtype=float) * rate.to_numpy(dtype=float)
        return out

    def cost_of_stage(self, _: Any, planned: bool) -> float:
        """What the contracts cost beyond the market price of their fuel, in the day-ahead plan or in what was done."""
        self.collect()
        done = self.taken
        self.taken = self.planned if planned else done
        try:
            return sum(line["value"] for line in self.objective_terms())
        finally:
            self.taken = done

    def objective_terms(self) -> list[dict[str, Any]]:
        """The lines of the cost breakdown, with the weights of the objective."""
        difference = payments = 0.0
        omega = {t.year: self._omega(t) for t in self.terms}
        block = self.results()
        for f in block["fuels"]:
            difference += omega[f["year"]] * (f["spotCost"] + f["contractCost"] - f["atMarketPrice"])
            payments += omega[f["year"]] * f["takeOrPayCost"]
        return [{"label": "Fuel contracts, difference from the market price", "value": difference}, {"label": "Take-or-pay payments", "value": payments}]


def refuse(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"{SHEET}: {detail}")


def go_on(found: list[Term], left: dict[str, float] | None) -> list[Term]:
    """The terms of a run that goes on from another one: with what that run left of them."""
    if left is None:
        return found
    return [replace(t, quantity=None if t.quantity is None else left.get(t.label("maximum"), t.quantity), take=left.get(t.label("take"), t.take)) for t in found]


def prepare(run: ContractRun, ctx: Any) -> Callable[[Any, Any], None]:
    run.follow(ctx)
    ctx.state.setdefault(chain_paths.STATE_PLAN_MAKERS, []).append(run.plan_rows)
    ctx.state.setdefault(STATE_KEEP, []).append(run.keep_plan)
    ctx.state.setdefault(STATE_COSTS, []).append(run.cost_of_stage)
    ctx.state.setdefault(chain_paths.STATE_HAND_OVER, {})[HAND_OVER] = run.left
    return run.contribute
