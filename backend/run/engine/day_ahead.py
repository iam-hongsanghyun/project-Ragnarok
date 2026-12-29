r"""Day-ahead and real-time runs: decide on a forecast, operate on what happens.

Each rolling window is one day-ahead decision. It is solved with the forecast of load, wind and solar, and fixes the on/off state of the slow
units for the rows it commits. The same rows are then solved again in short intervals with the actual values. The storage levels and
unit states that real time leaves are the start of the next day-ahead window. The run's results are those of real time.

Algorithm:
    Day-ahead window :math:`d` over the rows :math:`[s_d, e_d)`, which commits :math:`[s_d, c_d)`:

    $$ (\hat u, \hat p, \hat r, \hat\lambda) = \arg\min\ C(u, p, r) \quad\text{with } \hat D_t,\ \hat a_{g,t},\ \text{state at } s_d $$
    ASCII: the ST problem of the window with the forecast load D^ and availability a^

    Real time at :math:`\tau = s_d, s_d + k, \dots < c_d`, over :math:`[\tau, h)` and committing :math:`[\tau, \tau + k)`:

    $$ \min\ C(u, p, r) \quad\text{with } u_{g,t} = \hat u_{g,t}\ (g \in S,\ t < c_d), \quad
       D_t = \begin{cases} D^{act}_t & t < \tau + k + m \\ \hat D_t & \text{else} \end{cases}, \quad
       \sum_g r_{g,t} \ge \begin{cases} \sigma R_t & t < \tau + k \\ R_t & \text{else} \end{cases} $$
    ASCII: u[g,t] = u^[g,t] for slow units g and t < c; actual values for t < tau+k+m, the forecast after that;
           reserve >= sigma*R[t] in the interval that is settled, R[t] after it

    Forecast from the error model (load of one row; wind and solar the same, the share of capacity kept within its largest value or 1):

    $$ \hat D_{i,t} = \max(0,\ D^{act}_{i,t}(1 + s\,z_{i,t})), \qquad z_{i,t} = \sqrt{c}\,x_t + \sqrt{1-c}\,y_{i,t}, \qquad
       x_t = \rho^{w_t} x_{t-1} + \sqrt{1 - \rho^{2 w_t}}\,\xi_t $$
    ASCII: D^ = max(0, D*(1 + s*z)); z = sqrt(c)*x + sqrt(1-c)*y; x[t] = rho^w * x[t-1] + sqrt(1 - rho^(2w)) * noise, y the same per asset

    :math:`C`: cost of the window (currency), :math:`u`: on/off state, :math:`p`: output (MW), :math:`r`: reserve held (MW), :math:`\lambda`: price
    (currency/MWh), :math:`D`: load (MW), :math:`a`: available share of capacity (per unit), :math:`S`: the slow units, :math:`k`: interval (rows),
    :math:`m`: rows after the interval whose actual values are known, :math:`h`: end of the look-ahead, :math:`R`: reserve requirement (MW),
    :math:`\sigma`: share of it still held, :math:`s`: standard deviation of the error (share of the actual value), :math:`c`: correlation between
    assets of one kind, :math:`\rho`: correlation of an error with that of the hour before, :math:`w_t`: length of a row (h).

**What the two results say.** With a perfect forecast, :math:`h = e_d` and :math:`\sigma = 1`, real time keeps the plan of the window: the rest of
an optimal plan is optimal for the rest of the window. The run then costs what the rolling run costs, up to the solver's gap and ties.

**Cyclic, planned and limited things** behave as in a rolling run. A limit that a rolling run spreads by hours gives real time what is left of the
window's share, less what the earlier intervals used and what the plan still uses after a short look-ahead (:class:`.rolling.Share`).
"""
from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from .day_ahead_config import Config  # the settings belong to this module
from .rolling import Path, WindowFailure

maintenance_schedule = use("outages_app.maintenance_schedule")
outages = use("outages_app.samples")
DEFAULTS = use("engine.DEFAULTS")
OPTION_KEY = use("engine.OPTION_KEY")
parse = use("engine.parse")
META_FORECAST_FROM = use("engine.META_FORECAST_FROM")
META_GIVE_WAY = use("engine.META_GIVE_WAY")
META_RESERVE = use("engine.META_RESERVE")
META_SHARE = use("engine.META_SHARE")
META_STORAGE = use("engine.META_STORAGE")
PRICE_CAP_SHARE = use("engine.PRICE_CAP_SHARE")
STORAGE = use("engine.STORAGE")
apply_storage_path = use("engine.apply_storage_path")
carry_state = use("engine.carry_state")
end_instants = use("engine.end_instants")
operating_cost_range = use("engine.operating_cost_range")
storage_component = use("engine.storage_component")
read_snapshot_table = use("utils.read_snapshot_table")

LOAD_SHEET = "RAGNAROK_ForecastLoad"
AVAILABILITY_SHEET = "RAGNAROK_ForecastAvailability"
#: Column of the generators and links sheets: true = the day-ahead state binds this unit, false = it does not, whatever its minimum up time.
SLOW_COLUMN = "day_ahead_slow"
#: ``n.meta`` key: what outages of a sample changed, before they did. Only between the build and the solve.
META_BEFORE_OUTAGES = "ragnarok_before_outages"
#: ``RunContext.state`` key of the :class:`Outcome`.
STATE_KEY = "day_ahead"
#: ``RunContext.state`` key of the :class:`Runner`, made by the hook of ``backend/market/structure/day_ahead``.
STATE_RUNNER = "day_ahead_runner"
COMMITTABLE = {"generators": "Generator", "links": "Link", "processes": "Process"}
_log = logging.getLogger("pypsa.solver")


# ── the forecast ─────────────────────────────────────────────────────────────


def _stream(seed: int, name: str) -> np.random.Generator:
    """Random numbers of one name: another asset in the model does not change them."""
    return np.random.default_rng([seed, int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big")])


def _series(rng: np.random.Generator, keep: np.ndarray) -> np.ndarray:
    """A standard normal series whose value keeps the share ``keep[t]`` of the one before."""
    noise = rng.standard_normal(len(keep))
    out = np.empty(len(keep))
    last = 0.0
    for t, (k, x) in enumerate(zip(keep, noise)):
        last = x if t == 0 else k * last + math.sqrt(1.0 - k * k) * x
        out[t] = last
    return out


def errors(kind: str, names: list[str], hours: np.ndarray, cfg: Config) -> np.ndarray:
    """Standard normal errors ``(rows, names)`` of one kind (``load``, ``wind`` or ``solar``); see the module docstring."""
    keep = np.power(cfg.persistence, hours)
    common = _series(_stream(cfg.seed, kind), keep)
    own = [_series(_stream(cfg.seed, f"{kind}/{name}"), keep) for name in names]
    return math.sqrt(cfg.correlation) * common[:, None] + math.sqrt(1.0 - cfg.correlation) * np.array(own).reshape(len(names), len(hours)).T


def _sheet(model: dict[str, Any] | None, sheet: str, snapshots: pd.Index, known: pd.Index, what: str) -> pd.DataFrame:
    """A forecast the user wrote: snapshot by name, on the rows of the run. Every row of a column that is used needs a value."""
    frame = read_snapshot_table(model, sheet, "cap")
    if frame.empty:
        return pd.DataFrame(index=snapshots)
    frame = frame.loc[:, frame.notna().any()]
    if unknown := [c for c in frame.columns if c not in known]:
        raise ValueError(f"{sheet}: no {what} has the name {', '.join(map(str, unknown[:4]))}{' ...' if len(unknown) > 4 else ''}.")
    frame = frame.reindex(pd.DatetimeIndex(snapshots) if isinstance(frame.index, pd.DatetimeIndex) else snapshots.astype(str))
    if (missing := frame.isna()).any().any():
        column = missing.any().idxmax()
        raise ValueError(f"{sheet}: '{column}' has no value at {frame.index[missing[column]][0]}. Fill every hour of the run, or clear the column.")
    return frame.set_axis(snapshots)


@dataclass
class Versions:
    """Values of a module that depend on the load: with what happens and with the forecast, dense ``(snapshot x name)``."""

    component: str
    attr: str
    actual: pd.DataFrame
    forecast: pd.DataFrame


#: ``RunContext.state`` key of the :class:`Versions` that modules hand to the :class:`Runner`.
STATE_INPUTS = "day_ahead_inputs"
#: ``RunContext.state`` key: ``(first row, end)`` functions called after every day-ahead solve, for results that a module keeps itself.
STATE_KEEP = "day_ahead_keep"
#: ``RunContext.state`` key: ``(network, planned) -> currency`` functions, for costs that no component of the network carries. The network holds the
#: results of the stage that ``planned`` names.
STATE_COSTS = "day_ahead_costs"


@dataclass
class _Table:
    """One input of the network with two versions: what happens and what was forecast. ``write`` puts either into some rows."""

    n: Any
    component: str
    attr: str
    actual: pd.DataFrame  # dense, (snapshot x name), only names whose forecast differs
    forecast: pd.DataFrame
    original: pd.DataFrame = field(init=False)

    def __post_init__(self) -> None:
        dynamic = self.n.components[self.component].dynamic
        self.original = dynamic[self.attr]
        dense = self.original.copy()
        for name in self.actual.columns:
            dense[name] = self.actual[name].astype(float)  # a column of whole numbers would refuse a forecast with decimals
        dynamic[self.attr] = dense

    def write(self, rows: slice, forecast: bool) -> None:
        frame = self.n.components[self.component].dynamic[self.attr]
        source = self.forecast if forecast else self.actual
        at = frame.columns.get_indexer(source.columns)
        frame.iloc[rows, at] = source.iloc[rows].to_numpy()

    def restore(self) -> None:
        self.n.components[self.component].dynamic[self.attr] = self.original


def _differing(actual: pd.DataFrame, forecast: pd.DataFrame) -> list[str]:
    return [c for c in forecast.columns if not np.array_equal(actual[c].to_numpy(dtype=float), forecast[c].to_numpy(dtype=float))]


def renewables(n: Any) -> dict[str, list[str]]:
    """Wind and solar generators whose output is limited by a series, by kind."""
    is_variable_renewable = use("utils.is_variable_renewable")

    varying = set(n.generators_t.p_max_pu.columns)
    out: dict[str, list[str]] = {"wind": [], "solar": []}
    for name, carrier in n.generators["carrier"].astype(str).items():
        if name in varying and is_variable_renewable(carrier):
            out["wind" if "wind" in carrier.lower() else "solar"].append(name)
    return out


def error_groups(n: Any, cfg: Config) -> list[tuple[str, float, list[str]]]:
    """``(kind, error, generators)`` of the error model: wind and solar by :func:`renewables`, and every carrier with an error of its own
    (``cfg.carrier_error``). Generators of one kind share the common part of the error; a carrier that is neither wind nor solar is a kind by itself."""
    own = dict(cfg.carrier_error)
    carrier = n.generators["carrier"].astype(str)
    out: list[tuple[str, float, list[str]]] = []
    kinds = renewables(n)
    for kind, error in (("wind", cfg.wind_error), ("solar", cfg.solar_error)):
        by_error: dict[float, list[str]] = {}
        for name in kinds[kind]:
            by_error.setdefault(own.get(carrier[name], error), []).append(name)
        out += [(kind, e, names) for e, names in by_error.items()]
    known = {name for names in kinds.values() for name in names}
    for c, error in own.items():
        out.append((c, error, [str(g) for g in n.generators.index[carrier == c] if g not in known]))
    return [(kind, error, names) for kind, error, names in out if names]


def forecast_load(n: Any, model: dict[str, Any] | None, cfg: Config) -> pd.DataFrame:
    """The forecast load (MW): the sheet first, the error model for what it leaves out."""
    hours = n.snapshot_weightings["generators"].to_numpy(dtype=float)
    load = n.get_switchable_as_dense("Load", "p_set").copy()
    given = _sheet(model, LOAD_SHEET, n.snapshots, n.loads.index, "load")
    drawn = [x for x in load.columns if x not in given]
    if cfg.load_error > 0 and drawn:
        load[drawn] = np.maximum(0.0, load[drawn] * (1.0 + cfg.load_error * errors("load", drawn, hours, cfg)))
    load[given.columns] = given
    return load


def forecasts(n: Any, model: dict[str, Any] | None, cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The forecast load (MW) and availability (per unit): the sheets first, the error model for what they leave out."""
    hours, load = n.snapshot_weightings["generators"].to_numpy(dtype=float), forecast_load(n, model, cfg)
    groups = error_groups(n, cfg)
    pu = n.get_switchable_as_dense("Generator", "p_max_pu")
    given = _sheet(model, AVAILABILITY_SHEET, n.snapshots, n.generators.index, "generator")
    share = pu[[*dict.fromkeys([*(name for _, _, names in groups for name in names), *given.columns])]].copy()
    for kind, error, names in groups:
        drawn = [x for x in names if x not in given]
        if error > 0 and drawn:
            top = np.maximum(1.0, share[drawn].max())
            share[drawn] = np.clip(share[drawn] * (1.0 + error * errors(kind, drawn, hours, cfg)), 0.0, top.to_numpy())
    share[given.columns] = given
    return load, share


# ── outages nobody saw coming ────────────────────────────────────────────────


def keep_before_outages(n: Any, model: dict[str, Any], sample: int) -> None:
    """Remember the availability and ramp limits of the units of an outage sample, before the outages are written into them."""
    kept: dict[tuple[str, str], dict[str, np.ndarray]] = {}
    for component, name in outages.read(model, sample):
        static = n.components[component].static
        if name in static.index:
            kept[component, name] = {
                a: n.get_switchable_as_dense(n.components[component].name, a)[name].to_numpy(dtype=float, copy=True)
                for a in ("p_max_pu", "p_min_pu", "ramp_limit_up", "ramp_limit_down") if a in static.columns
            }
    n.meta[META_BEFORE_OUTAGES] = kept


class _Surprises:
    """The outages of a sample as a solve knows them: those that have begun, with the instant the unit is back."""

    def __init__(self, n: Any, model: dict[str, Any], sample: int, before: dict[tuple[str, str], dict[str, np.ndarray]]) -> None:
        self.n = n
        events = outages.read(model, sample)
        self.units = [(key, events[key], base) for key, base in before.items()]
        self.original = {(c, a): n.components[c].dynamic[a] for (c, _), base in before.items() for a in base}
        for (component, attr), frame in self.original.items():
            dense = frame.copy()
            for (c, name), _, base in self.units:
                if c == component and attr in base and name not in dense:
                    dense[name] = base[attr]
            n.components[component].dynamic[attr] = dense

    def write(self, rows: slice, known_to: pd.Timestamp) -> None:
        """Into ``rows``: what the outages that began before ``known_to`` leave."""
        times = self.n.snapshots
        for (component, name), events, base in self.units:
            seen = [o for o in events if o.start is None or o.start < known_to]
            always = sum(o.share for o in seen if o.start is None)
            dated = [o for o in seen if o.start is not None]
            out = np.clip(always + (maintenance_schedule.out_share(dated, times) if dated else np.zeros(len(times))), 0.0, 1.0)
            trips = np.concatenate(([out[0] > always + 1e-9], np.diff(out) > 1e-9))
            left = {a: v * (1.0 - out) for a, v in base.items() if a in ("p_max_pu", "p_min_pu")}
            if "ramp_limit_up" in base:
                left["ramp_limit_up"], _ = maintenance_schedule.reachable_ramps(base["ramp_limit_up"], base["ramp_limit_down"], left["p_min_pu"], left["p_max_pu"], out)
                left["ramp_limit_down"] = np.where(trips, np.nan, base["ramp_limit_down"])
            for attr, now in left.items():
                frame = self.n.components[component].dynamic[attr]
                frame.iloc[rows, frame.columns.get_loc(name)] = now[rows]

    def restore(self) -> None:
        for (component, attr), frame in self.original.items():
            self.n.components[component].dynamic[attr] = frame


# ── the units the day-ahead state binds ──────────────────────────────────────


def slow_units(n: Any, model: dict[str, Any] | None, cfg: Config) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Committable units by component: ``(slow, fast)``. PyPSA counts ``min_up_time`` in rows; the comparison is in hours."""
    step = float(n.snapshot_weightings["generators"].median()) if len(n.snapshots) else 1.0
    slow: dict[str, list[str]] = {}
    fast: dict[str, list[str]] = {}
    for component in COMMITTABLE:
        if component not in n.components.keys():
            continue
        static = n.components[component].static
        if static.empty or "committable" not in static.columns:
            continue
        stated = {str(r.get("name")): r.get(SLOW_COLUMN) for r in (model or {}).get(component) or [] if isinstance(r, dict)}
        for name in static.index[static["committable"].astype(bool)]:
            cell = stated.get(name)
            if cell is None or str(cell).strip() == "":
                is_slow = float(static.at[name, "min_up_time"]) * step >= cfg.slow_hours - 1e-9
            elif (word := str(cell).strip().lower()) in ("true", "1", "1.0", "yes"):
                is_slow = True
            elif word in ("false", "0", "0.0", "no"):
                is_slow = False
            else:
                raise ValueError(f"{component} '{name}': {SLOW_COLUMN} must be true, false or blank, got {cell!r}.")
            (slow if is_slow else fast).setdefault(component, []).append(name)
    return slow, fast


# ── solving ──────────────────────────────────────────────────────────────────


@dataclass
class Outcome:
    """What a run leaves for its results (:mod:`backend.market.structure.day_ahead.results`)."""

    cfg: Config
    slow: dict[str, list[str]]
    fast: dict[str, list[str]]
    load: pd.DataFrame  # forecast, MW
    share: pd.DataFrame  # forecast available share of wind, solar and the generators of the sheet, per unit
    plan: dict[tuple[str, str], pd.DataFrame] = field(default_factory=dict)  # (component, attribute) -> day-ahead values
    reserve: dict[str, pd.DataFrame] = field(default_factory=dict)  # product suffix -> requirement, shortfall, price and what is paid, of day-ahead
    released: list[dict[str, Any]] = field(default_factory=list)
    #: By window: ``(time, limit, amount in its unit)`` of every limit that real time could not keep.
    missed: dict[int, list[tuple[str, str, float]]] = field(default_factory=dict)
    solves: int = 0  # of real time
    priced: bool = True
    failed: str | None = None  # where the run stopped


def _output_frames(n: Any) -> dict[tuple[str, str], pd.DataFrame]:
    """The hourly results in the network."""
    out = {}
    for component in n.components.keys():
        c = n.components[component]
        inputs = set(c.defaults.index[c.defaults["status"].astype(str).str.startswith("Input")])
        for attr, frame in c.dynamic.items():
            if attr not in inputs and not frame.empty:
                out[component, attr] = frame
    return out


def solve_for_prices(n: Any, kwargs: dict[str, Any]) -> bool:
    """Solve ``n.model`` once more with its on/off decisions fixed, which gives it prices. False when it has none afterwards."""
    m = n.model
    whole = [*m.binaries, *m.integers]
    if not whole:
        return True
    try:
        for name in whole:
            m.variables[name].fix()
            m.variables[name].relax()
        status, _ = m.solve(solver_name=kwargs.get("solver_name"), io_api=kwargs.get("io_api"), **(kwargs.get("solver_options") or {}))
    except (NotImplementedError, ValueError) as exc:
        _log.warning("no prices for this solve: %s", exc)
        return False
    if status != "ok":
        return False
    n.optimize.assign_solution()
    n.optimize.assign_duals(True)
    n.optimize.post_processing()
    return True


def _storage_targets(n: Any, start: int, end: int, cfg: Config, cap_share: float) -> list[tuple[Path, str, float]]:
    """The day-ahead storage levels with the worth of a stored MWh, for a real-time solve that stops before ``end``."""
    _, voll = operating_cost_range(n)
    planned = set(n.meta.get(META_STORAGE) or [])  # these follow the plan of a chain
    ends = end_instants(n.snapshots)[start:end].as_unit("ns").asi8
    lowest = n.get_switchable_as_dense("Store", "e_min_pu").min() * n.stores["e_nom"]  # below 0 for a buffer that counts from the demand
    out = []
    for component, level in (("storage_units", "state_of_charge"), ("stores", "e")):
        dynamic = n.components[component].dynamic
        for name in n.components[component].static.index:
            if name in planned or name not in dynamic[level]:
                continue
            worth = np.maximum(dynamic["mu_energy_balance"][name].to_numpy(dtype=float)[start:end], 0.0) if name in dynamic["mu_energy_balance"] else np.zeros(end - start)
            path = Path(
                kind=STORAGE, name=name, method="target", band=cfg.storage_band, times=ends,
                values=np.maximum(dynamic[level][name].to_numpy(dtype=float)[start:end], min(0.0, float(lowest.get(name, 0.0)))), prices=np.append(worth[1:], 0.0),
            )
            sheet, eta = storage_component(n, path)
            out.append((path, sheet, math.inf if voll is None else cap_share * eta * voll))
    return out


def has_prices(state: dict[str, Any] | None) -> bool:
    """Whether every on/off problem of the run was solved again for its prices."""
    out = (state or {}).get(STATE_KEY)
    return out is not None and out.cfg.pricing and out.priced


class Runner:
    """The two stages over all windows of a run. Everything it changes in the network's inputs is put back at the end."""

    def __init__(
        self, n: Any, model: dict[str, Any] | None, cfg: Config, *, outage_sample: int | None = None, reserve: Any = None,
        price_cap_share: float = PRICE_CAP_SHARE, on_solves: Callable[[int], None] | None = None,
        inputs: list[Versions] | None = None, keep: list[Callable[[int, int], None]] | None = None,
    ) -> None:
        """
        Args:
            n: the network, as a rolling run gets it.
            model: the model the network was built from (the forecast sheets and :data:`SLOW_COLUMN`).
            cfg: the settings.
            outage_sample: the outage sample the run obeys.
            reserve: the run's ``SolvedReserve``, or ``None`` without a reserve.
            price_cap_share: highest price of a storage level, as a share of what avoids load shedding.
            inputs: further inputs with two versions. For loads they replace the forecast.
            keep: called with the first row and the end of every day-ahead solve.
            on_solves: told the number of solves when it is known, and again when one is added.
        """
        self.n, self.cfg, self.reserve, self.cap_share, self.on_solves = n, cfg, reserve, price_cap_share, on_solves or (lambda _: None)
        before = n.meta.pop(META_BEFORE_OUTAGES, None)
        self.keep = keep or []
        load, share = forecasts(n, model, cfg)
        for given in inputs or []:
            if (given.component, given.attr) == ("loads", "p_set"):
                load[given.forecast.columns] = given.forecast
        slow, fast = slow_units(n, model, cfg)
        self.out = Outcome(cfg, slow, fast, load, share)
        self.surprises = _Surprises(n, model or {}, int(outage_sample or 0), before) if cfg.surprise_outages and before else None
        self.tables = self._tables(load, share)
        self.tables += [_Table(n, v.component, v.attr, v.actual, v.forecast) for v in inputs or [] if v.component != "loads"]
        step = float(n.snapshot_weightings["generators"].median())
        self.interval = 1 if cfg.interval_hours is None else max(1, math.ceil(cfg.interval_hours / step - 1e-9))
        self.ahead = None if cfg.lookahead_hours is None else math.ceil(cfg.lookahead_hours / step - 1e-9)
        self.known = math.ceil(cfg.known_hours / step - 1e-9)

    def _tables(self, load: pd.DataFrame, share: pd.DataFrame) -> list[_Table]:
        n, out = self.n, []
        actual = n.get_switchable_as_dense("Load", "p_set")
        if names := _differing(actual, load):
            out.append(_Table(n, "loads", "p_set", actual[names].copy(), load[names]))
        surprised = {name for (c, name), _, _ in self.surprises.units if c == "generators"} if self.surprises else set()
        highest = n.get_switchable_as_dense("Generator", "p_max_pu")
        names = _differing(highest, share)
        if both := surprised & set(names):
            raise ValueError(f"{AVAILABILITY_SHEET}: {', '.join(sorted(both)[:4])} also has outages that nobody sees coming. Clear the column, or set outages to known.")
        if names:
            lowest = n.get_switchable_as_dense("Generator", "p_min_pu")
            out.append(_Table(n, "generators", "p_max_pu", highest[names].copy(), share[names]))
            if raised := [g for g in names if (lowest[g] > share[g]).any()]:  # a lowest output above what the forecast leaves
                out.append(_Table(n, "generators", "p_min_pu", lowest[raised].copy(), np.minimum(lowest[raised], share[raised])))
        return out

    def _write(self, start: int, known: int, end: int) -> None:
        """Actual values into the rows from ``start`` to ``known``, the forecast into those up to ``end``."""
        self.n.meta[META_FORECAST_FROM] = known
        for table in self.tables:
            table.write(slice(start, known), forecast=False)
            table.write(slice(known, end), forecast=True)
        if self.surprises:
            times = self.n.snapshots
            self.surprises.write(slice(start, end), times[known] if known < len(times) else end_instants(times)[-1])

    def _solve(self, start: int, end: int, extra: Callable[[Any, Any], None], kwargs: dict[str, Any], price: bool) -> tuple[str, str]:
        n = self.n
        base = kwargs["extra_functionality"]

        def both(net: Any, snapshots: Any) -> None:
            extra(net, snapshots)
            base(net, snapshots)

        status, condition = n.optimize(n.snapshots[start:end], **{**kwargs, "extra_functionality": both})
        if status == "ok" and price and not solve_for_prices(n, kwargs):
            self.out.priced = False
        return str(status), str(condition)

    def run(
        self, windows: list[tuple[int, int, int]], *, before_window: Callable[[int, int, int], None] | None = None, **kwargs: Any,
    ) -> WindowFailure | None:
        """Solve all windows. Arguments and result as of :func:`backend.run.engine.rolling.optimize_windows`."""
        n = self.n
        self.count = sum(1 + math.ceil((c - s) / self.interval) for s, c, _ in windows)
        self.on_solves(self.count)
        for table in self.tables:  # nothing is known yet, also of the rows after a window
            table.write(slice(None), forecast=True)
        try:
            for i, (start, commit_end, solve_end) in enumerate(windows):
                if start:
                    carry_state(n, start)
                    if before_window is not None:
                        before_window(i, start, solve_end)
                n.meta["ragnarok_rolling_step"] = commit_end - start
                self._write(start, start, solve_end)
                status, condition = self._solve(start, solve_end, lambda *_: None, kwargs, self.cfg.pricing or self.ahead is not None)
                if status != "ok":
                    self.out.failed = f"the day-ahead problem from {n.snapshots[start]}"
                    return WindowFailure(i, status, condition)
                self._keep_plan(start, commit_end)
                failure = self._real_time(i, start, commit_end, solve_end, kwargs)
                if failure is not None:
                    return failure
                n.meta["ragnarok_rolling_committed"] = commit_end
            return None
        finally:
            for table in reversed(self.tables):  # two may change the same input
                table.restore()
            if self.surprises:
                self.surprises.restore()
            for key in (META_SHARE, META_RESERVE, META_FORECAST_FROM, META_GIVE_WAY):
                n.meta.pop(key, None)

    def _keep_plan(self, start: int, end: int) -> None:
        for keep in self.keep:
            keep(start, end)
        for key, frame in _output_frames(self.n).items():
            kept = self.out.plan.setdefault(key, pd.DataFrame(index=self.n.snapshots, dtype=float))
            for name in frame.columns.difference(kept.columns):
                kept[name] = np.nan
            now = frame.reindex(self.n.snapshots[start:end])  # PyPSA keeps some results of its own only for the rows it solved
            kept.iloc[start:end, kept.columns.get_indexer(frame.columns)] = now.to_numpy(dtype=float)
        if self.reserve is not None:
            rows = self.n.snapshots[start:end]
            for suffix, solved in self.reserve.products():
                part = pd.DataFrame({
                    "requirement": solved.requirement(rows), "shortfall": solved.shortfall(rows), "price": solved.prices(self.n).reindex(rows),
                    "paid": solved.held_prices(self.n).reindex(rows),
                })
                kept = self.out.reserve.get(suffix)
                self.out.reserve[suffix] = part if kept is None else pd.concat([kept, part])

    def _real_time(self, i: int, start: int, commit_end: int, solve_end: int, kwargs: dict[str, Any]) -> WindowFailure | None:
        n = self.n
        targets = _storage_targets(n, start, solve_end, self.cfg, self.cap_share) if self.ahead is not None else []
        bound = {c: list(names) for c, names in self.out.slow.items()}
        n.meta[META_SHARE] = (start, commit_end, solve_end)
        for now in range(start, commit_end, self.interval):
            done = min(now + self.interval, commit_end)
            end = solve_end if self.ahead is None else min(solve_end, done + self.ahead)
            if now > start:
                carry_state(n, now)
            n.meta["ragnarok_rolling_step"] = commit_end - now
            n.meta[META_RESERVE] = (now, done - now, self.cfg.reserve_held)
            self._write(now, min(done + self.known, end), end)

            def extra(net: Any, snapshots: Any, hold: bool = True, now: int = now, end: int = end) -> None:
                if hold:
                    self._bind(net, bound, now, min(commit_end, end))
                if end < solve_end:
                    for path, component, cap in targets:
                        apply_storage_path(net, path, snapshots, component, cap)

            self.out.solves += 1
            status, condition = self._solve(now, end, extra, kwargs, self.cfg.pricing)
            self.out.missed.pop(i, None)  # the limits hold over the whole window, so the last solve of it counts
            for hold, give_way in ((False, False), (True, True), (False, True)):
                if status == "ok" or not (hold or any(bound.values())) or (give_way and operating_cost_range(n)[1] is None):
                    continue
                self.count += 1
                self.on_solves(self.count)
                if give_way:
                    n.meta[META_GIVE_WAY] = {}
                status, condition = self._solve(now, end, lambda net, sns, e=extra, h=hold: e(net, sns, h), kwargs, self.cfg.pricing)
                if status == "ok" and not hold:
                    self._release(bound, now, done, commit_end)
                if status == "ok" and give_way:
                    found = [(label, float(n.model.variables[v].solution)) for v, label in n.meta[META_GIVE_WAY].items()]
                    self.out.missed[i] = [(str(n.snapshots[now]), label, amount) for label, amount in found if amount > 1e-6]
                n.meta.pop(META_GIVE_WAY, None)
            if status != "ok":
                self.out.failed = f"real time at {n.snapshots[now]}"
                return WindowFailure(i, status, condition)
            n.meta["ragnarok_rolling_committed"] = done
        n.meta.pop(META_SHARE, None)
        n.meta.pop(META_RESERVE, None)
        return None

    def _bind(self, n: Any, bound: dict[str, list[str]], start: int, end: int) -> None:
        """The day-ahead state of the slow units, for the rows of the day."""
        import xarray as xr

        rows = n.snapshots[start:end]
        for component, names in bound.items():
            variable = f"{COMMITTABLE[component]}-status"
            plan = self.out.plan.get((component, "status"))
            if not names or variable not in n.model.variables or plan is None:
                continue
            status = n.model.variables[variable]
            dim = next(d for d in status.dims if d != "snapshot")
            present = [g for g in names if g in set(status.indexes[dim]) and g in plan]
            if not present:
                continue
            values = xr.DataArray(plan.loc[rows, present].fillna(0.0).to_numpy(), coords={"snapshot": rows, dim: present}, dims=("snapshot", dim))
            n.model.add_constraints(status.sel({"snapshot": rows, dim: present}) == values, name=f"day_ahead_state_{component}")

    def _release(self, bound: dict[str, list[str]], now: int, done: int, day_end: int) -> None:
        """No solution kept the day-ahead state. The units that left it are free for the rest of the day."""
        for component, names in bound.items():
            actual, plan = self.n.components[component].dynamic["status"], self.out.plan.get((component, "status"))
            if plan is None:
                continue
            rows = slice(now, day_end)
            left = [
                g for g in names if g in actual and g in plan
                and (np.abs(actual[g].to_numpy(dtype=float)[rows] - np.nan_to_num(plan[g].to_numpy(dtype=float)[rows])) > 0.5).any()
            ]
            bound[component] = [g for g in names if g not in left]
            self.out.released += [{"component": component, "name": g, "time": str(self.n.snapshots[now])} for g in left]
