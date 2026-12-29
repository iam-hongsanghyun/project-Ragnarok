"""In-solve operating-reserve (spinning reserve) co-optimization.

Adds a reserve dispatch variable and headroom/requirement constraints to the
linopy model *inside* ``extra_functionality`` — i.e. before the solve, so the
reserve requirement competes with energy dispatch for capacity in the same LP
that clears the market. This is what makes the reserve price a genuine
opportunity cost (the dual of the requirement constraint) rather than a
post-hoc derived number.

Algorithm:
    Decision variable (added to the model, not derived after the solve):
        $$ r_{g,t} \\ge 0 \\quad \\forall g \\in \\text{eligible}, \\; t \\in \\text{snapshots} $$
        ASCII: r[g,t] >= 0, MW of reserve held by generator g at snapshot t.

    Headroom constraint (``reserve_headroom``) — dispatch plus reserve must
    fit under available capacity:
        $$ p_{g,t} + r_{g,t} \\le p_{nom,g} \\cdot pmax_{g,t} \\quad (\\text{fixed } g) $$
        $$ p_{g,t} + r_{g,t} - p_{nom,g}^{var} \\cdot pmax_{g,t} \\le 0 \\quad (\\text{extendable } g) $$
        ASCII: p[g,t] + r[g,t] <= p_nom[g] * p_max_pu[g,t]  (fixed capacity)
               p[g,t] + r[g,t] - p_nom_var[g] * p_max_pu[g,t] <= 0  (extendable)
        Units: p, r in MW; p_nom in MW; p_max_pu dimensionless in [0, 1].

    Requirement constraint (``reserve_requirement``) — the reserve pool must
    cover the configured product at every snapshot:
        $$ \\sum_{g \\in \\text{eligible}} r_{g,t} \\ge R_t \\quad \\forall t $$
        $$ R_t = \\text{fraction} \\cdot \\text{load}_t + \\text{largest\\_unit\\_mw} + R^{fix} $$
        ASCII: sum_g r[g,t] >= R_t, R_t = fraction*load_t + largest_unit_mw + requirementMw
        Units: r, R_t, largest_unit_mw, requirementMw in MW; fraction dimensionless; load_t in MW.
        ``requirementType`` picks the terms: ``fraction``, ``largestUnit``, ``both`` (fraction + largest unit), or
        ``fixed`` (``requirementMw`` alone, e.g. a grid code's reserve in MW). ``requirementMw`` > 0 is added to the
        other types too.

    Largest unit while the run chooses capacities (an extendable generator that may hold reserve): the term is a
    variable, one per group k of snapshots with the same units (an investment period), and the problem stays linear:
        $$ L_k \\ge P^{fix}_k, \\qquad L_k \\ge P_g \\;\\; \\forall g \\in G_k, \\qquad
           \\sum_g r_{g,t} - L_{k(t)} \\ge \\text{fraction} \\cdot \\text{load}_t + R^{fix} $$
        ASCII: L[k] >= Pfix[k];  L[k] >= P[g] for g in G[k];  sum_g r[g,t] - L[k(t)] >= fraction*load[t] + requirementMw
        Units: MW. Pfix: the largest unit of fixed size; G_k: the units sized here that exist in k. L only raises the
        requirement, so the solve keeps it at the maximum wherever reserve has a price; the reported requirement uses the
        maximum itself. Without such a unit the term is the constant ``largest_unit_mw``. A row counts as one unit.

    Spinning rule (``spinning: true``) - only a unit that is generating can hold reserve. Without it an idle unit
    "holds" its whole rating, so in an LP the requirement binds only at peak. With an on/off share
    $u_{g,t} \\in [0, 1]$, a minimum stable load $m_g$ and $P_{g,t} = p_{nom,g} \\cdot pmax_{g,t}$:
        $$ m_g P_{g,t} u_{g,t} \\le p_{g,t}, \\qquad p_{g,t} + r_{g,t} \\le P_{g,t} u_{g,t} $$
        Eliminating $u$ gives the constraint added for a generator that is not committable:
        $$ r_{g,t} \\le \\frac{1 - m_g}{m_g} \\, p_{g,t} $$
        ASCII: r[g,t] <= (1 - m[g]) / m[g] * p[g,t]   (with the headroom above: a unit at full output holds none,
               a unit at minimum load holds up to (1 - m) of its rating, an idle unit holds none)
        Units: m dimensionless in (0, 1): ``minStableLoad``, or the generators sheet column ``reserve_min_load_pu``.
        A committable generator has PyPSA's own status variable, so its headroom becomes
        $$ p_{g,t} + r_{g,t} \\le p_{nom,g} \\cdot pmax_{g,t} \\cdot status_{g,t} $$
        ASCII: p[g,t] + r[g,t] <= p_nom[g] * p_max_pu[g,t] * status[g,t]
        If this run also chooses its size, the product is not linear; PyPSA's own big-M form is used, next to the headroom
        of an extendable unit: p[g,t] + r[g,t] <= M[g] * status[g,t]. For a modular unit, status counts modules:
        p[g,t] + r[g,t] <= p_nom_mod[g] * p_max_pu[g,t] * status[g,t].

    Per-unit ceiling - generators sheet column ``reserve_max_pu`` (what a unit can ramp within the response time):
        $$ r_{g,t} \\le \\rho^{max}_g \\, p_{nom,g} $$
        ASCII: r[g,t] <= reserve_max_pu[g] * p_nom[g]   (p_nom: the capacity variable when it is extendable)

    Activity: a unit that is switched off (``active``) or outside its lifetime in an investment period holds no
    reserve and is not the largest unit there. ``p_max_pu`` above is multiplied by that 0/1 activity.

    Storage units (``includeStorageUnits: true``) hold reserve from standstill (p_nom: the capacity variable when the run
    chooses the size):
        $$ p^{dis}_{s,t} + r_{s,t} \\le p_{nom,s} \\cdot pmax_{s,t}, \\qquad
           r_{s,t} \\cdot h / \\eta^{dis}_s \\le soc_{s,t} $$
        ASCII: p_dispatch[s,t] + r[s,t] <= p_nom[s] * p_max_pu[s,t];  r[s,t] * h / efficiency_dispatch[s] <= soc[s,t]
        Units: h = ``reserveDurationHours`` (hours the reserve must be sustained; must be stated); soc in MWh.
        The spinning rule does not apply to them (pumped hydro starts within the response time).

    Flexible demand (``includeFlexDemand: true``, ``flexDemandNames`` for some of it) holds what it can draw less and still make up:
    :mod:`backend.component.demand.flexible.flex_reserve`. Its reserve joins the sum of the requirement.

    Shortfall (``shortfallPrice`` given; blank = the requirement above, which must hold):
        $$ \\sum_g r_{g,t} + s_t \\ge R_t, \\quad s_t \\ge 0, \\qquad
           \\text{penalty} = \\pi^{s} \\sum_t w_t \\, \\omega_{y(t)} \\, s_t $$
        ASCII: sum_g r[g,t] + s[t] >= R[t], s[t] >= 0;  penalty = shortfallPrice * sum_t w[t] * omega[period of t] * s[t]
        Units: s in MW; shortfallPrice in currency per MW and hour; w_t in hours; omega: objective weight of the
        investment period (1 without periods). So the reserve price is never above ``shortfallPrice``, and equals it
        where reserve is short.

    Optional reserve cost term added to the objective (only when
    ``reserveCost > 0`` — the default is 0, in which case the reserve price
    is purely the headroom constraint's shadow cost):
        $$ \\text{extra cost} = \\text{reserveCost} \\cdot \\sum_{g,t} w_t \\, \\omega_{y(t)} \\, r_{g,t} $$
        ASCII: extra_cost = reserveCost * sum_{g,t} w[t] * omega[period of t] * r[g,t]
        Units: reserveCost in currency per MW and hour; extra_cost in currency.

    Forecast error of wind and solar (``windError``, ``solarError``, shares; blank = none) adds to the requirement
        $$ \\epsilon^{wind} \\sum_{g \\in wind} P_g \\, pmax_{g,t} + \\epsilon^{solar} \\sum_{g \\in solar} P_g \\, pmax_{g,t} $$
        ASCII: windError * available wind[t] + solarError * available solar[t]  (MW; available, not dispatched)
        With a size that the run chooses, P_g is its variable and the term moves to the left-hand side.
        ``carrierErrors`` ({carrier: share}) states the share of any carrier; it goes before the two shares above, which find wind by "wind" in the
        carrier name and take every other variable renewable as solar.

    Several units lost at once (``largestUnitCount`` c, blank = 1): the largest unit counts c times, also a size that the run chooses,
        $$ R^{unit}_t = c \\, \\max_g P_g $$
        ASCII: R_unit[t] = c * max_g P[g]   (MW; 2 = two units of the largest size, N-2)

    More products (``products``): up and down, with response times, on the same units - see :mod:`.products`.

    Regions (``regionColumn``): one requirement per region instead of one for the system - see :mod:`.regions`.

Eligibility: ``eligible = supply_gens - shed_gens`` (never let the
load-shedding backstop provide reserve), further restricted to
non-variable-renewable carriers when ``providers == "thermal"``, and to the
generators a ``providerSelector`` names (``column=value|value&column2=value``,
read on the generators sheet, else on the generator's bus - the selector form
of ``RAGNAROK_CarrierOutputCap``).

Reading the solution back (rolling-horizon safe): the variable is named
``Generator-r`` (``<Component>-<attr>`` naming), so PyPSA's own
``assign_solution()`` generically persists it into ``n.generators_t.r`` the
same way it persists ``Generator-p`` — including across rolling-horizon
windows, where each window's ``extra_functionality`` call gets a *fresh*
``n.model`` (linopy rebuilds the model from scratch per window) and therefore
cannot see a prior window's solved ``Generator-r``. ``extract_reserve_results``
reads provision from ``n.generators_t.r`` for this reason, not from
``n.model`` directly.

The reserve price (currency per MW held for one hour) is the dual of
``reserve_requirement`` over the snapshot's weight in the objective, the same
correction PyPSA makes for ``marginal_price``:
    $$ \\pi_t = \\lambda_t / (w_t \\, \\omega_{y(t)}) $$
    ASCII: price[t] = dual[t] / (w[t] * omega[period of t])
    Units: dual in currency/MW; w_t in hours; omega: objective weight of the investment period (1 without periods).
PyPSA keeps no dual of a constraint without a component, and a rolling run
builds a new ``n.model`` per window. :class:`SolvedReserve` therefore reads
each window's dual before the next window is built on. On MILP / committable
runs (or any solve where linopy has no dual), the price series comes back
empty rather than raising.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import regions

group_members = use("selectors.group_members")
model_frames = use("selectors.model_frames")
parse_group = use("selectors.parse_group")
carrier_color = use("engine.carrier_color")
META_RESERVE = use("engine.META_RESERVE")
is_variable_renewable = use("utils.is_variable_renewable")
shedding_names = use("utils.shedding_names")

_log = logging.getLogger("pypsa.solver")

_EPS = 1e-6

#: The shortfall variable (MW by snapshot). No dash in the name: PyPSA stores ``<Component>-<attr>`` variables only, so
#: :class:`SolvedReserve` reads it.
SHORTFALL = "reserve_shortfall"
#: Carrier under which the results show reserve held by flexible demand.
FLEX_LABEL = "Flexible demand"
#: The largest unit (MW by group of snapshots) while the run chooses capacities.
LARGEST = "reserve_largest_unit"


def _snapshot_label(snapshot: Any) -> str:
    """ISO-format a snapshot, handling multi-investment-period tuples."""
    iso_text = use("utils.iso_text")

    if isinstance(snapshot, tuple) and len(snapshot) == 2:
        _period, timestep = snapshot
        return iso_text(timestep)
    try:
        return pd.Timestamp(snapshot).isoformat()
    except Exception:
        return iso_text(snapshot)


def _eligible_generators(
    n: pypsa.Network,
    supply_gens: list[str],
    shed_gens: list[str],
    providers: str,
) -> list[str]:
    """Reserve-eligible generators: supply gens minus shed gens, minus
    variable-renewable carriers when ``providers == "thermal"``."""
    shed_set = set(shed_gens)
    eligible = [g for g in supply_gens if g not in shed_set]
    if providers == "thermal":
        carriers = n.generators["carrier"] if "carrier" in n.generators.columns else pd.Series(dtype=str)
        eligible = [g for g in eligible if not is_variable_renewable(carriers.get(g, ""))]
    return eligible


def _largest_unit(n: pypsa.Network, snapshots: Any, sizes: pd.Series) -> pd.Series:
    """The largest of ``sizes`` (MW by generator) among the generators active at each snapshot, 0 when none is."""
    names = list(sizes.index)
    return (_activity(n, "generators", snapshots, names) * sizes.astype(float).fillna(0.0)).max(axis=1).fillna(0.0)


@dataclass(frozen=True)
class _SizedUnits:
    """The part of the ``largestUnit`` term that this solve decides: units whose capacity is a variable.

    Snapshots with the same units and the same fixed term form a group (an investment period), which needs one variable."""

    names: list[str]  # extendable generators that may hold reserve
    group: np.ndarray  # group of each snapshot
    fixed: np.ndarray  # MW of the largest fixed unit, by group
    active: np.ndarray  # (group x name): the unit exists there
    count: float = 1.0  # how often the largest unit counts; ``fixed`` has it already

    @classmethod
    def of(cls, n: pypsa.Network, snapshots: Any, names: list[str], fixed: pd.Series, count: float = 1.0) -> _SizedUnits | None:
        """``None`` when no such unit is active in these snapshots: the term is then the constant ``fixed``."""
        active = _activity(n, "generators", snapshots, names).to_numpy() if names else np.zeros((len(snapshots), 0))
        if not active.any():
            return None
        rows, group = np.unique(np.column_stack([fixed.to_numpy(dtype=float), active]), axis=0, return_inverse=True)
        return cls(names, group.reshape(-1), rows[:, 0], rows[:, 1:] > 0.0)

    def largest(self, capacity: np.ndarray) -> np.ndarray:
        """The term (MW) at each snapshot, for the ``capacity`` the solve chose (MW by name)."""
        chosen = self.count * np.where(self.active, np.nan_to_num(capacity, nan=0.0), 0.0).max(axis=1)
        return np.maximum(self.fixed, chosen)[self.group]


def _activity(n: pypsa.Network, component: str, snapshots: Any, names: list[str]) -> pd.DataFrame:
    """1.0 where a unit exists and is switched on (``active``, ``build_year``, ``lifetime``), else 0.0: (snapshot x name)."""
    return n.components[component].get_activity_mask(snapshots, pd.Index(names)).reindex(index=snapshots, columns=names).astype(float)


def forecast_error(n: pypsa.Network, reserve_cfg: dict[str, Any], snapshots: Any, area: regions.Area | None = None) -> pd.DataFrame | None:
    """MW of reserve asked for per MW of each wind and solar generator (snapshot x generator); ``None`` without such a term.
    ``area``: only what is in a region."""
    shares = {key: _number(reserve_cfg, key, 0.0) for key in ("windError", "solarError")}
    own = _carrier_errors(reserve_cfg)
    if not any(v > 0 for v in (*shares.values(), *own.values())):
        return None
    shed, carriers = set(shedding_names(n.generators)), n.generators["carrier"].astype(str)
    share = {g: own[carriers[g]] if carriers[g] in own else shares["windError" if "wind" in carriers[g].lower() else "solarError"]
             for g in n.generators.index
             if g not in shed and (carriers[g] in own or is_variable_renewable(carriers[g])) and (area is None or area.has("generators", g))}
    names = [g for g, v in share.items() if v > 0]
    available = n.get_switchable_as_dense("Generator", "p_max_pu").reindex(index=snapshots, columns=names) * _activity(n, "generators", snapshots, names)
    return available * pd.Series(share, dtype=float)[names]


REQUIREMENT_TYPES = ("fraction", "largestUnit", "both", "fixed")
PROVIDERS = ("all", "thermal")
MIN_LOAD_COLUMN = "reserve_min_load_pu"
#: Set in the config of one product of :mod:`.products`, which has no list of products itself.
PRODUCT_MARK = "_product"
MAX_RESERVE_COLUMN = "reserve_max_pu"


def _number(cfg: dict[str, Any], key: str, default: float) -> float:
    value = cfg.get(key)
    return default if value is None or value == "" else float(value)


def _stated(cfg: dict[str, Any], key: str, why: str) -> float:
    """The number as entered. ``ValueError`` with the field where none is."""
    if cfg.get(key) in (None, ""):
        raise ValueError(f"reserveConfig.{key} is not stated, and {why}. Enter it under Market > Reserves > Operating reserve.")
    return _number(cfg, key, 0.0)


def _carrier_errors(cfg: dict[str, Any]) -> dict[str, float]:
    """``carrierErrors``: the stated forecast error (share of the available output) by carrier."""
    return {str(k): float(v) for k, v in (cfg.get("carrierErrors") or {}).items() if v not in (None, "")}


def shortfall_price(cfg: dict[str, Any] | None) -> float | None:
    """The penalty of missing reserve (currency per MW and hour), or ``None``: the requirement must hold."""
    value = (cfg or {}).get("shortfallPrice")
    return None if value is None or str(value).strip() == "" else float(value)


def infeasible_hint(cfg: dict[str, Any] | None) -> str | None:
    """What to say when a run with this reserve block has no solution, or ``None`` when the reserve cannot be the cause."""
    if not bool((cfg or {}).get("enabled")) or all(shortfall_price(c) is not None for c in (cfg, *((cfg or {}).get("products") or []))):
        return None
    return ("The operating reserve may be the cause: it must be held in every snapshot, and load shedding holds none. "
            "Set a shortfall price in the reserve settings (reserveConfig.shortfallPrice) to see when and how much reserve is missing.")


def _objective_weights(n: pypsa.Network, snapshots: Any) -> pd.Series:
    """``w_t * omega_y`` of each snapshot: its hours in the objective times the weight of its investment period."""
    weight = n.snapshot_weightings["objective"].reindex(snapshots).astype(float)
    if isinstance(snapshots, pd.MultiIndex):
        weight = weight.mul(n.investment_period_weightings["objective"], level=0)
    return weight


def validate_reserve_config(reserve_cfg: dict[str, Any]) -> None:
    """Refuse a reserve plan that cannot be honoured as written (``ValueError``; the hook turns it into a 400).

    A reserve rule that is mis-read must stop the run, not loosen it: an unknown requirement type, a negative or
    non-numeric number, ``fixed`` with no MW, a spinning rule with no minimum stable load in (0, 1), a
    malformed ``providerSelector``, or a non-positive ``reserveDurationHours``.
    """
    cfg = reserve_cfg or {}
    if not bool(cfg.get("enabled")):
        return
    rtype = str(cfg.get("requirementType") or "")
    if not rtype:
        raise ValueError(f"reserveConfig.requirementType is not stated: {', '.join(REQUIREMENT_TYPES)}. Choose it under Market > Reserves > Operating reserve.")
    if rtype not in REQUIREMENT_TYPES:
        raise ValueError(f"reserveConfig.requirementType must be one of {', '.join(REQUIREMENT_TYPES)}, got {rtype!r}.")
    try:
        req_mw = _number(cfg, "requirementMw", 0.0)
        hours = None if cfg.get("reserveDurationHours") in (None, "") else float(cfg["reserveDurationHours"])
        fraction = _number(cfg, "fraction", 0.0)
        cost = _number(cfg, "reserveCost", 0.0)
        penalty = shortfall_price(cfg)
        errors = {key: _number(cfg, key, 0.0) for key in ("windError", "solarError")}
        count = _number(cfg, "largestUnitCount", 1.0)
        errors |= {f"carrierErrors[{k}]": v for k, v in _carrier_errors(cfg).items()}
        response = cfg.get("responseMinutes")
        response = None if response is None or response == "" else float(response)
        m = cfg.get("minStableLoad")
        m = None if m is None or m == "" else float(m)
    except (TypeError, ValueError, AttributeError):
        raise ValueError("reserveConfig: fraction, requirementMw, minStableLoad, reserveDurationHours, reserveCost, shortfallPrice, "
                         "windError, solarError, carrierErrors ({carrier: share}), largestUnitCount and responseMinutes must be numbers.") from None
    providers = cfg.get("providers")
    if providers not in (None, "", *PROVIDERS):
        raise ValueError(f"reserveConfig.providers must be one of {', '.join(PROVIDERS)}, got {providers!r}. For any other choice state providerSelector "
                         "(column=value|value).")
    for key, value in (("fraction", fraction), ("reserveCost", cost), ("largestUnitCount", count), *errors.items()):
        if not np.isfinite(value) or value < 0:
            raise ValueError(f"reserveConfig.{key} must be a finite number >= 0, got {cfg.get(key, value)!r}.")
    if penalty is not None and (not np.isfinite(penalty) or penalty <= 0):
        raise ValueError(f"reserveConfig.shortfallPrice must be above 0 (currency per MW and hour), got {cfg.get('shortfallPrice')!r}. "
                         "Leave it blank when the reserve must always be held.")
    if not np.isfinite(req_mw) or req_mw < 0:
        raise ValueError(f"reserveConfig.requirementMw must be a finite MW >= 0, got {cfg.get('requirementMw')!r}.")
    if rtype == "fixed" and req_mw <= 0 and not any(v > 0 for v in errors.values()) and not regions.stated(cfg):
        raise ValueError("reserveConfig.requirementType 'fixed' needs requirementMw > 0.")
    if response is not None and not 0.0 < response < np.inf:
        raise ValueError(f"reserveConfig.responseMinutes must be > 0 (minutes), got {cfg.get('responseMinutes')!r}. Leave it blank for no ramp limit.")
    if bool(cfg.get("spinning")) and (m is None or not 0.0 < m < 1.0):
        raise ValueError("reserveConfig.spinning needs minStableLoad in (0, 1): the minimum stable load of a unit, "
                         f"as a share of its available output (column {MIN_LOAD_COLUMN} overrides it per generator).")
    if rtype in ("fraction", "both") and not regions.stated(cfg):
        _stated(cfg, "fraction", f"the requirement is a share of the load (requirementType {rtype})")
    if cfg.get("includeStorageUnits") or cfg.get("includeFlexDemand"):
        _stated(cfg, "reserveDurationHours", "storage units or flexible demand hold the reserve, which must last that long")
    if hours is not None and (not np.isfinite(hours) or hours <= 0):
        raise ValueError(f"reserveConfig.reserveDurationHours must be > 0, got {cfg.get('reserveDurationHours')!r}.")
    selector = str(cfg.get("providerSelector") or "").strip()
    if selector:
        try:
            parsed = parse_group(selector)
        except Exception as exc:  # noqa: BLE001 - parse_group raises an HTTPException; the message is what matters
            raise ValueError(f"reserveConfig.providerSelector {selector!r}: {getattr(exc, 'detail', exc)}") from None
        if parsed is None:
            raise ValueError(f"reserveConfig.providerSelector {selector!r} must be column=value (e.g. fuel=coal|lng).")
    regions.validate(cfg)
    if not cfg.get(PRODUCT_MARK):
        from .products import validate_products

        validate_products(cfg)


def requirement_series(
    n: pypsa.Network,
    reserve_cfg: dict[str, Any],
    snapshots: Any,
    sizes: pd.Series,
    capacity: pd.Series | None = None,
    area: regions.Area | None = None,
) -> tuple[pd.Series, pd.Series, list[str]]:
    """The reserve requirement R_t (MW) on ``snapshots``, the largest unit in it, and the words for the other terms.

    R_t = [fraction * load_t] + [largest unit] + [requirementMw] - see the module docstring. ``sizes``: capacity (MW) of
    the generators that may hold reserve; those the solve still has to size are left out. ``capacity``: MW of every
    generator, for the forecast error of wind and solar; ``None``: ``p_nom``, and nothing for those the solve sizes. ``area``: a region, whose
    load, wind and solar count.
    """
    cfg = reserve_cfg or {}
    rtype = str(cfg.get("requirementType") or "")
    req_mw = max(0.0, _number(cfg, "requirementMw", 0.0))
    use_fraction = rtype in ("fraction", "both")
    use_largest_unit = rtype in ("largestUnit", "both")
    if rtype not in REQUIREMENT_TYPES:
        raise ValueError(f"reserveConfig.requirementType must be one of {', '.join(REQUIREMENT_TYPES)}, got {rtype!r}.")
    requirement = pd.Series(0.0, index=snapshots)
    parts: list[str] = []
    if use_fraction:
        fraction = _stated(cfg, "fraction", f"the requirement {'' if area is None else 'of a region '}is a share of the load (requirementType {rtype})")
        load = n.get_switchable_as_dense("Load", "p_set").reindex(snapshots)
        load_t = (load if area is None else load[[x for x in load.columns if area.has("loads", x)]]).sum(axis=1).fillna(0.0)
        requirement = requirement + fraction * load_t
        parts.append(f"{fraction:.1%} of {'load' if area is None else 'its load'}")
    largest = _number(cfg, "largestUnitCount", 1.0) * _largest_unit(n, snapshots, sizes) if use_largest_unit and len(sizes) else pd.Series(0.0, index=snapshots)
    if req_mw > 0:
        requirement = requirement + req_mw
        parts.append(f"{req_mw:,.6g} MW fixed")
    if (errors := forecast_error(n, cfg, snapshots, area)) is not None:
        if capacity is None:
            capacity = n.generators["p_nom"].where(~n.generators["p_nom_extendable"].astype(bool), 0.0)
        requirement = requirement + (errors * capacity.reindex(errors.columns).astype(float).fillna(0.0)).sum(axis=1)
        parts += [f"{_number(cfg, key, 0.0):.1%} of available {word}" for key, word in (("windError", "wind"), ("solarError", "solar")) if _number(cfg, key, 0.0) > 0]
        parts += [f"{share:.1%} of available {carrier}" for carrier, share in _carrier_errors(cfg).items() if share > 0]
    return requirement + largest, largest, parts


def _select_providers(n: pypsa.Network, eligible: list[str], selector: str, model: dict[str, Any] | None) -> list[str]:
    """``eligible`` restricted to the generators ``selector`` names (generators sheet columns, else the bus's)."""

    gens, buses = model_frames(model, n)
    named = set(group_members(selector, gens, buses))
    return [g for g in eligible if g in named]


def providers_of_network(n: pypsa.Network, reserve_cfg: dict[str, Any], model: dict[str, Any] | None = None) -> list[str]:
    """The generators that ``reserve_cfg`` lets hold reserve, read without a solve. ``model``: the workbook rows, for ``providerSelector``."""
    gens = n.generators
    eligible = _eligible_generators(n, list(gens.index), shedding_names(gens), str(reserve_cfg.get("providers") or "all"))
    if selector := str(reserve_cfg.get("providerSelector") or "").strip():
        eligible = _select_providers(n, eligible, selector, model)
    if (found := regions.plan(n, reserve_cfg, model)) is not None:
        eligible = [g for g in eligible if found.holds("generators", g)]
    return eligible


def requirement_of_network(n: pypsa.Network, reserve_cfg: dict[str, Any], snapshots: Any, model: dict[str, Any] | None = None,
                           sizes: pd.Series | None = None) -> pd.Series:
    """The reserve requirement (MW) of a network whose capacities are known: what a run with ``reserve_cfg`` asks for.

    Args:
        n: the network; it needs no solve.
        reserve_cfg: ``reserveConfig``.
        snapshots: the snapshots to state it for.
        model: the workbook rows, for ``providerSelector``.
        sizes: capacity (MW) of every generator; ``None``: ``p_nom``. A unit counts with its rating while it exists, also when it is out.

    With regions it is the sum of theirs: reserve held for another region is held once, so sharing does not change it.
    """
    sizes = n.generators["p_nom"] if sizes is None else sizes
    if (found := regions.plan(n, reserve_cfg, model)) is not None:
        return sum((requirement_of_region(n, r, providers_of_network(n, reserve_cfg, model), snapshots, sizes) for r in found.regions if r.asks),
                   pd.Series(0.0, index=snapshots))
    return requirement_series(n, reserve_cfg, snapshots, sizes[providers_of_network(n, reserve_cfg, model)], sizes)[0]


def requirement_of_region(n: pypsa.Network, region: regions.Region, providers: list[str], snapshots: Any, sizes: pd.Series) -> pd.Series:
    """The requirement (MW) of one region whose capacities are known. ``providers``: the generators that may hold the product."""
    mine = [g for g in providers if region.area.has("generators", g)]
    return requirement_series(n, region.cfg, snapshots, sizes[mine], sizes, region.area)[0]


def _storage_providers(n: pypsa.Network) -> list[str]:
    """Storage units that can hold reserve: with a size above 0, or one that this solve chooses, and variables in ``n.model``."""
    if not len(n.storage_units) or "StorageUnit-p_dispatch" not in n.model.variables:
        return []
    su = n.storage_units
    p_dis = n.model["StorageUnit-p_dispatch"]
    built = set(p_dis.indexes[next(d for d in p_dis.dims if d != "snapshot")])
    return [s for s in su.index if s in built and (bool(su["p_nom_extendable"].get(s, False)) or float(su["p_nom"].get(s, 0.0) or 0.0) > 0.0)]


def _sheet_column(n: pypsa.Network, model: dict[str, Any] | None, column: str, names: list[str]) -> pd.Series:
    """A generators-sheet column PyPSA does not keep (``reserve_min_load_pu`` ...), as floats by generator (NaN: blank).

    A cell that is not blank and not a number is a ``ValueError``: read as blank, it would drop a limit without a word."""

    gens, _ = model_frames(model, n)
    if column not in gens:
        return pd.Series(np.nan, index=names, dtype=float)
    cells = gens[column].reindex(names)
    values = pd.to_numeric(cells, errors="coerce").astype(float)
    text = [g for g in names if pd.isna(values[g]) and not pd.isna(cells[g]) and str(cells[g]).strip()]
    if text:
        raise ValueError(f"{column} is not a number for " + ", ".join(f"{g} ({cells[g]!r})" for g in text))
    return values


def _dense(frame: pd.DataFrame, names: list[str], like: Any) -> Any:
    """A (snapshot x name) frame as a DataArray on the coordinates of ``like``, a variable of the same component.

    PyPSA's own coordinates are used because those of an investment-period run have two levels.
    """
    import xarray as xr

    dim = next(d for d in like.dims if d != "snapshot")
    picked = like.sel({dim: names})
    return xr.DataArray(frame.reindex(columns=names).to_numpy(dtype=float), coords=picked.labels.coords, dims=["snapshot", dim])


class SolvedReserve:
    """What the solve used and found, kept across the windows of a rolling run: requirement, providers, shortfall, and the requirement's dual.

    ``n.model`` holds the last window only, so :meth:`collect` is called when the next one is built and once at the end.
    """

    def __init__(self, suffix: str = "") -> None:
        self._suffix = suffix  # of the names of this product's rows in the model
        self.root: SolvedReserve = self  # the entry of product 1, which has all others
        self._more: dict[str, SolvedReserve] = {}
        self._open: tuple[Any, Any, _SizedUnits | None, pd.DataFrame | None] | None = None  # snapshots and linopy model whose solution is not read yet
        self._values: dict[Any, float] = {}
        self._need: dict[Any, float] = {}
        self._short: dict[Any, float] = {}
        self.providers: list[str] = []  # generators that could hold the reserve
        self.used = False  # the reserve is in at least one solve
        self.plan: regions.Plan | None = None  # the regions of this product; each then has its own entry in ``_more``
        self.region: regions.Region | None = None  # the region this entry is for
        self._traded: regions.Traded | None = None
        self._pairs: dict[Any, np.ndarray] = {}  # MW of every pair of the product
        self._received: dict[Any, float] = {}
        self._lent: dict[Any, float] = {}
        self._above: dict[Any, float] = {}  # dual of "what it lends is held": what a MW held here is worth above the price

    def of(self, suffix: str) -> SolvedReserve:
        """The same for another product (:mod:`.products`); ``""`` is this one."""
        if suffix == self._suffix:
            return self
        if suffix not in self._more:
            self._more[suffix] = SolvedReserve(suffix)
            self._more[suffix].root = self.root
        return self._more[suffix]

    def products(self) -> list[tuple[str, SolvedReserve]]:
        """This product and the others that were in a solve: ``(suffix, its reserve)``. A product with regions has one entry for each of them."""
        return [(s, r) for s, r in ((self._suffix, self), *self._more.items()) if r.plan is None]

    def watch(self, snapshots: Any, model: Any, requirement: pd.Series, providers: list[str], sized: _SizedUnits | None = None,
              errors: pd.DataFrame | None = None, region: regions.Region | None = None, traded: regions.Traded | None = None) -> None:
        """A model was built for ``snapshots`` with this ``requirement`` (MW); its dual exists after the solve.

        With ``sized``, the requirement holds the largest fixed unit, and the solve adds what it builds above that; ``errors``: MW per MW
        of the wind and solar that it sizes. ``traded``: where the model has what the region holds for others and they for it."""
        self.collect()
        self.region, self._traded = region, traded
        self._need.update(zip(snapshots, requirement.astype(float)))
        self.providers = providers
        self.used = True
        self._open = (snapshots, model, sized, errors)

    def state(self, n: pypsa.Network, requirement: np.ndarray, providers: list[str], price: np.ndarray, missing: np.ndarray) -> None:
        """Take the result of something other than a solve (the auction): MW and currency per MW and hour on every snapshot of ``n``."""
        self._need = dict(zip(n.snapshots, map(float, requirement)))
        self._short = dict(zip(n.snapshots, map(float, missing)))
        self._values = dict(zip(n.snapshots, map(float, price * _objective_weights(n, n.snapshots).to_numpy(dtype=float))))
        self.providers, self.used = providers, True

    def collect(self) -> None:
        """Read the dual and the shortfall of the watched model and let go of the model. Later solves of a snapshot replace earlier ones."""
        if self._open is None:
            return
        (snapshots, model, sized, errors), self._open = self._open, None
        for t in snapshots:
            for kept in (self._values, self._short, self._received, self._lent, self._above, self._pairs):
                kept.pop(t, None)
        if sized is not None or errors is not None:
            try:
                p_nom = model.variables["Generator-p_nom"].solution
                built = {tuple(names): p_nom.sel({p_nom.dims[0]: names}).values.astype(float)
                         for names in (sized.names if sized else [], list(errors.columns) if errors is not None else [])}
            except Exception:  # noqa: BLE001 - a failed window has no solution
                return
            above = np.zeros(len(snapshots))
            if sized is not None:
                above = above + sized.largest(built[tuple(sized.names)]) - sized.fixed[sized.group]
            if errors is not None:
                above = above + errors.to_numpy(dtype=float) @ np.nan_to_num(built[tuple(errors.columns)], nan=0.0)
            for t, mw in zip(snapshots, above):
                self._need[t] += float(mw)
        if SHORTFALL + self._suffix in model.variables:
            try:
                short = np.asarray(model.variables[SHORTFALL + self._suffix].solution.values, dtype=float)
            except Exception:  # noqa: BLE001 - a failed window has no solution
                return
            self._short.update((t, float(v)) for t, v in zip(snapshots, short) if not np.isnan(v))
        traded = self._traded
        if traded is not None and (traded.into or traded.out):
            try:
                moved = np.nan_to_num(np.asarray(model.variables[traded.variable].solution.values, dtype=float), nan=0.0)
            except Exception:  # noqa: BLE001 - a failed window has no solution
                return
            for kept, at in ((self._received, traded.into), (self._lent, traded.out)):
                kept.update(zip(snapshots, map(float, moved[:, at].sum(axis=1))))
            self._pairs.update(zip(snapshots, moved))
        if len(model.binaries) or len(model.integers):  # no dual exists; HiGHS hands back zeros, which are not prices
            return
        if traded is not None and traded.row:
            try:
                above = np.asarray(model.constraints[traded.row].dual.values, dtype=float)
            except Exception:  # noqa: BLE001 - as below
                return
            self._above.update((t, -float(v)) for t, v in zip(snapshots, above) if not np.isnan(v))
        if self.region is not None and not self.region.asks:  # it has no requirement, so only what is held there has a price
            self._values.update((t, 0.0) for t in self._above)
            return
        try:
            dual = np.asarray(model.constraints["reserve_requirement" + self._suffix].dual.values, dtype=float)
        except Exception:  # noqa: BLE001 - a MILP, a failed window, or no reserve in this solve: no dual
            return
        self._values.update((t, float(v)) for t, v in zip(snapshots, dual) if not np.isnan(v))

    def requirement(self, snapshots: Any) -> pd.Series:
        """The requirement (MW) as the solve had it, with the capacity it chose; 0 where nothing was solved."""
        self.collect()
        return pd.Series([self._need.get(t, 0.0) for t in snapshots], index=snapshots, dtype=float)

    def shortfall(self, snapshots: Any) -> pd.Series:
        """The reserve that was missing (MW); 0 where nothing was solved or the requirement had to hold."""
        self.collect()
        return pd.Series([self._short.get(t, 0.0) for t in snapshots], index=snapshots, dtype=float)

    def moved(self, snapshots: Any) -> tuple[pd.Series, pd.Series]:
        """``(held elsewhere for this region, held here for others)``, MW."""
        self.collect()
        return tuple(pd.Series([kept.get(t, 0.0) for t in snapshots], index=snapshots, dtype=float) for kept in (self._received, self._lent))  # type: ignore[return-value]

    def traded_pairs(self, snapshots: Any, number: int) -> np.ndarray:
        """``(T, pairs)`` MW held for another region, in the order of the plan of this product."""
        assert self.plan is not None
        found: dict[Any, np.ndarray] = {}
        for r in self.plan.regions:
            entry = self.root.of(r.suffix)
            entry.collect()
            found.update(entry._pairs)
        return np.array([found.get(t, np.zeros(number)) for t in snapshots]).reshape(len(snapshots), number)

    def prices(self, n: pypsa.Network) -> pd.Series:
        """Price per MW and hour on the snapshots that have a dual (the module docstring has the equation)."""
        return self.held_prices(n) if self.region is not None and not self.region.asks else self._per_hour(n, self._values)

    def held_prices(self, n: pypsa.Network) -> pd.Series:
        """What a MW held is paid, per hour: the price, or more in a region that holds all it has for others (:mod:`.regions`)."""
        self.collect()
        return self._per_hour(n, {t: v + self._above.get(t, 0.0) for t, v in self._values.items()} if self._above else self._values)

    def _per_hour(self, n: pypsa.Network, duals: dict[Any, float]) -> pd.Series:
        self.collect()
        weight = _objective_weights(n, n.snapshots)
        dual = pd.Series([duals.get(t, np.nan) for t in n.snapshots], index=n.snapshots, dtype=float)
        return (dual / weight.where(weight > 0)).dropna()


def who_can_hold(n: pypsa.Network, reserve_cfg: dict[str, Any], model: dict[str, Any] | None, others: bool = False) -> tuple[list[str], list[str]]:
    """The generators and the storage units of ``n.model`` that may hold the reserve ``reserve_cfg`` describes. ``others``: something else can too."""
    providers = str(reserve_cfg.get("providers", "all") or "all")
    selector = str(reserve_cfg.get("providerSelector") or "").strip()
    include_storage = bool(reserve_cfg.get("includeStorageUnits"))
    named = providers_of_network(n, reserve_cfg, model)
    # PyPSA gives a unit that is never active in this run no variables. With a shortfall price such a run is short of all
    # its reserve; a rule that names no generator at all is a mistake with any price.
    gen_p = n.model["Generator-p"]
    built = set(gen_p.indexes[next(d for d in gen_p.dims if d != "snapshot")])
    eligible = [g for g in named if g in built]
    storage = _storage_providers(n) if include_storage else []
    if (found := regions.plan(n, reserve_cfg, model)) is not None:
        storage = [s for s in storage if found.holds("storage_units", s)]

    if not eligible and ((selector and not named) or (not storage and not others and (shortfall_price(reserve_cfg) is None or not named))):
        raise ValueError(
            f"no generator {'or storage unit ' if include_storage else ''}of this run can hold it"
            + (f" (providerSelector {selector!r}, providers {providers!r})" if selector else f" (providers {providers!r})")
            + (" in a region that asks for reserve or may hold it for one that does" if found is not None else "")
        )
    return eligible, storage


def committed(n: pypsa.Network, names: list[str]) -> list[str]:
    """Those of ``names`` that have PyPSA's own on/off status in ``n.model``."""
    if "committable" not in n.generators.columns or "Generator-status" not in n.model.variables:
        return []
    status = n.model["Generator-status"]
    known = set(status.indexes[next(d for d in status.dims if d != "snapshot")])
    return [g for g in names if bool(n.generators["committable"].get(g, False)) and g in known]


def per_status(n: pypsa.Network, committable: list[str], extendable: list[str], p_max_pu: pd.DataFrame) -> pd.DataFrame:
    """MW that one unit of status frees: the rating; one module of a modular unit; for a unit whose size is chosen here,
    PyPSA's own big-M, with the size itself bounded by the headroom on the capacity variable."""
    gens = n.generators
    modular = [g for g in committable if float(gens["p_nom_mod"].get(g, 0.0) or 0.0) > 0.0]
    freed = p_max_pu[committable] * gens.loc[committable, "p_nom"].fillna(0.0)
    for g in modular:
        freed[g] = p_max_pu[g] * float(gens["p_nom_mod"][g])
    if chosen := [g for g in committable if g in extendable and g not in modular]:
        for g, big_m in big_m_of(n, chosen).items():
            freed[g] = big_m
    return freed


def big_m_of(n: pypsa.Network, names: list[str]) -> dict[str, float]:
    """PyPSA's big-M (MW) of committable generators whose size is chosen here."""
    c = n.components["generators"]
    values = c.get_committable_big_m_values(names=pd.Index(names, name="name"), max_pu=c.get_bounds_pu(attr="p")[1], committable_big_m=n._committable_big_m)
    return {g: float(values.sel(name=g)) for g in names}


def min_stable_loads(n: pypsa.Network, reserve_cfg: dict[str, Any], names: list[str], model: dict[str, Any] | None) -> tuple[pd.Series, int]:
    """The minimum stable load (per unit) of ``names`` for the spinning rule, and how many state their own."""
    m_own = _sheet_column(n, model, MIN_LOAD_COLUMN, names)
    wrong = m_own[(m_own < 0.0) | (m_own >= 1.0)]  # blank or 0: the default
    if len(wrong):
        raise ValueError(f"{MIN_LOAD_COLUMN} must be in (0, 1) for " + ", ".join(f"{g} ({v:g})" for g, v in wrong.items()))
    own = (m_own > 0.0) & (m_own < 1.0)
    m_g = m_own.where(own, _number(reserve_cfg, "minStableLoad", float("nan")))
    if m_g.isna().any() or not ((m_g > 0.0) & (m_g < 1.0)).all():
        raise ValueError("spinning rule: no minimum stable load in (0, 1) for " + ", ".join(m_g.index[~((m_g > 0.0) & (m_g < 1.0))].astype(str)))
    return m_g, int(own.sum())


def max_reserve(n: pypsa.Network, names: list[str], model: dict[str, Any] | None) -> pd.Series:
    """The column ``reserve_max_pu`` (share of p_nom), blank = no ceiling."""
    r_max = _sheet_column(n, model, MAX_RESERVE_COLUMN, names)
    if (r_max < 0.0).any():
        raise ValueError(f"{MAX_RESERVE_COLUMN} must be >= 0 for " + ", ".join(f"{g} ({v:g})" for g, v in r_max[r_max < 0.0].items()))
    return r_max


def _held_share(n: pypsa.Network, snapshots: Any) -> pd.Series | None:
    """Share of the requirement that real time still holds in the interval it settles (:mod:`backend.run.engine.day_ahead`); ``None`` = all."""
    stated = (n.meta or {}).get(META_RESERVE)
    if stated is None or stated[2] == 1.0:
        return None
    first, rows, share = stated
    return pd.Series(1.0, index=snapshots).where(~snapshots.isin(n.snapshots[first:first + rows]), share)


def require(
    n: pypsa.Network,
    reserve_cfg: dict[str, Any],
    snapshots: Any,
    held: list[Any],
    eligible: list[str],
    solved: SolvedReserve | None,
    notes: list[str],
    suffix: str = "",
    model: dict[str, Any] | None = None,
) -> list[str]:
    """Add the requirement of one product, its shortfall and its costs to ``n.model``. Returns the words for its terms.

    ``held``: the reserve variables. ``eligible``: the generators among those that hold it. ``suffix``: of the names in the model. ``model``: the
    workbook rows, for the regions.
    """
    if (found := regions.plan(n, reserve_cfg, model, suffix)) is not None:
        return regions.require(n, found, reserve_cfg, snapshots, held, eligible, solved, notes, suffix)
    return require_one(n, reserve_cfg, snapshots, held, eligible, solved, notes, suffix)


def require_one(
    n: pypsa.Network,
    reserve_cfg: dict[str, Any],
    snapshots: Any,
    held: list[Any],
    eligible: list[str],
    solved: SolvedReserve | None,
    notes: list[str],
    suffix: str = "",
    *,
    region: regions.Region | None = None,
    extra: list[Any] | None = None,
    traded: regions.Traded | None = None,
    can_receive: bool = False,
) -> list[str]:
    """:func:`require` for the whole system or for one ``region``. ``extra``: MW by snapshot that count beside what is held there."""
    gens = n.generators
    gen_p = n.model["Generator-p"]
    dim = next(d for d in gen_p.dims if d != "snapshot")
    extendable = [g for g in eligible if bool(gens["p_nom_extendable"].get(g, False))]
    cap_var = n.model["Generator-p_nom"] if "Generator-p_nom" in n.model.variables else None
    cap_dim = cap_var.dims[0] if cap_var is not None else None
    reserve_cost = _number(reserve_cfg, "reserveCost", 0.0)
    penalty = shortfall_price(reserve_cfg)
    known = [g for g in eligible if g not in extendable]
    asks, area = region is None or region.asks, None if region is None else region.area
    if asks:
        requirement, largest, parts = requirement_series(n, reserve_cfg, snapshots, gens.loc[known, "p_nom"], *(() if area is None else (None, area)))
    else:  # this region only holds reserve for others
        requirement, largest, parts = pd.Series(0.0, index=snapshots), pd.Series(0.0, index=snapshots), []
    held_share = _held_share(n, snapshots)
    if held_share is not None:
        requirement, largest = requirement * held_share, largest * held_share
    sized = None
    if asks and str(reserve_cfg.get("requirementType")) in ("largestUnit", "both"):
        count = _number(reserve_cfg, "largestUnitCount", 1.0)
        sized = _SizedUnits.of(n, snapshots, extendable, largest, count)
        parts.append(("" if count == 1.0 else f"{count:g} x ") + "largest unit (the capacity this run chooses"
                     + (f", at least {largest.max():.4g} MW)" if largest.max() > 0 else ")") if sized else f"largest unit ({largest.max():.4g} MW)")

    if region is not None:
        if asks and not held and not can_receive and penalty is None and float(requirement.max()) > _EPS:
            raise ValueError(f"{requirement.max():,.6g} MW are asked for, but nothing there can hold it and no other region may hold it for this one. "
                             "Let others share, name other providers, or set a shortfall price.")
    elif sized is None and float(requirement.abs().sum()) <= _EPS:
        notes.append(
            "Operating reserve: requirement evaluates to zero at every "
            "snapshot (no load and no eligible capacity) — reserve "
            "variable added but the requirement constraint is a no-op."
        )

    per_snapshot = gen_p.labels.isel({dim: 0}, drop=True)
    held = [r.sum(next(d for d in r.dims if d != "snapshot")) for r in held]
    weights = per_snapshot.copy(data=_objective_weights(n, snapshots).to_numpy(dtype=float))
    total_r = sum(held[1:], held[0]) if held else None
    if reserve_cost > 0 and total_r is not None:
        n.model.objective.expression = n.model.objective.expression + reserve_cost * (total_r * weights).sum()
    if not asks:
        if solved is not None:
            solved.of(suffix).watch(snapshots, n.model, requirement, eligible, region=region, traded=traded)
        return parts
    for more in extra or []:
        total_r = more if total_r is None else total_r + more
    if penalty is not None:
        short = n.model.add_variables(lower=0, coords=per_snapshot.coords, name=SHORTFALL + suffix)
        total_r = 1.0 * short if total_r is None else total_r + short
        n.model.objective.expression = n.model.objective.expression + penalty * (short * weights).sum()
    if sized is None:
        rhs = requirement
    else:
        # L[k] >= the largest fixed unit (its lower bound) and >= every capacity this run chooses; sum r - L[k(t)] >= the rest.
        import xarray as xr

        groups = pd.RangeIndex(len(sized.fixed), name="reserve_group")
        unit = n.model.add_variables(lower=xr.DataArray(sized.fixed, coords=[groups]), name=LARGEST + suffix)
        n.model.add_constraints(unit - sized.count * cap_var.sel({cap_dim: extendable}) >= 0, name="reserve_largest_unit_chosen" + suffix,
                                mask=xr.DataArray(sized.active, coords=[groups, pd.Index(extendable, name=cap_dim)]))
        member = xr.DataArray((sized.group[:, None] == groups.to_numpy()[None, :]).astype(float),
                              coords={**per_snapshot.coords, "reserve_group": groups}, dims=["snapshot", "reserve_group"])
        total_r = total_r - (unit * member).sum("reserve_group")
        rhs = requirement - largest
    errors = forecast_error(n, reserve_cfg, snapshots, area)
    if errors is not None:  # the size is a variable: its share of the forecast error moves to the left
        built = set(gen_p.indexes[dim])
        errors = errors[[g for g in errors.columns if g in built and bool(gens["p_nom_extendable"].get(g, False))]]
        errors = errors if errors.shape[1] else None
    if errors is not None:
        names = list(errors.columns)
        total_r = total_r - (cap_var.sel({cap_dim: names}) * _dense(errors, names, gen_p)).sum(dim)
    if total_r is None:  # a region without load and without anything that holds reserve
        return parts
    n.model.add_constraints(
        total_r >= per_snapshot.copy(data=rhs.to_numpy(dtype=float)), name="reserve_requirement" + suffix
    )
    if solved is not None:
        solved.of(suffix).watch(snapshots, n.model, requirement, eligible, sized, errors, region, traded)
    return parts


def apply_reserve_constraints(
    n: pypsa.Network,
    reserve_cfg: dict[str, Any],
    snapshots: Any,
    notes: list[str],
    model: dict[str, Any] | None = None,
    solved: SolvedReserve | None = None,
    providers_of_others: list[Any] | None = None,
) -> None:
    """Add the reserve variable + headroom/requirement constraints to ``n.model``.

    Called from ``extra_functionality`` (so ``n.model`` — the linopy Model —
    is available) for every optimize path: single-shot, rolling-horizon
    window, and SCLOPF. ``snapshots`` is the window currently being
    optimised; the reserve requirement is scoped to it exactly like the
    energy balance is.

    ``solved`` keeps the requirement and the price of every window. ``providers_of_others``: functions of other modules that hold
    reserve too (:data:`.products.STATE_PROVIDERS`).

    Raises when the reserve cannot be added as asked. The hook turns that into a
    failed run: a run is never solved without the reserve it was asked to hold.
    """
    from . import products

    if not reserve_cfg or not bool(reserve_cfg.get("enabled")):
        return

    providers = str(reserve_cfg.get("providers", "all") or "all")
    reserve_cost = _number(reserve_cfg, "reserveCost", 0.0)
    selector = str(reserve_cfg.get("providerSelector") or "").strip()
    spinning = bool(reserve_cfg.get("spinning"))
    penalty = shortfall_price(reserve_cfg)

    gens = n.generators
    gen_p = n.model["Generator-p"]
    dim = next(d for d in gen_p.dims if d != "snapshot")
    others = products.ask(n, snapshots, reserve_cfg, notes, providers_of_others or [])
    eligible, storage = who_can_hold(n, reserve_cfg, model, bool(others.get(1)))

    # Committable generators carry PyPSA's own status variable: with the spinning rule their headroom is
    # p + r <= p_nom * p_max_pu * status, so an offline unit holds no reserve.
    committable = committed(n, eligible) if spinning else []

    # p_max_pu per (snapshot, generator) — get_switchable_as_dense resolves
    # static + time-varying inputs uniformly (every generator gets a
    # column, static default already filled in), same source
    # apply_custom_constraints uses.
    p_max_pu = n.get_switchable_as_dense("Generator", "p_max_pu").reindex(
        index=snapshots, columns=eligible
    ) * _activity(n, "generators", snapshots, eligible)

    extendable_col = gens["p_nom_extendable"] if "p_nom_extendable" in gens.columns else pd.Series(False, index=gens.index)
    extendable = [g for g in eligible if bool(extendable_col.get(g, False))]
    fixed = [g for g in eligible if g not in extendable and g not in committable]

    r = n.model.add_variables(
        lower=0,
        coords=gen_p.sel({dim: eligible}).labels.coords,
        name="Generator-r",
    ) if eligible else None

    # ── Headroom: p + r <= available capacity ───────────────────────────
    if fixed:
        p_nom_fixed = gens.loc[fixed, "p_nom"].fillna(0.0)
        headroom_rhs_fixed = _dense(p_max_pu[fixed] * p_nom_fixed, fixed, gen_p)
        lhs_fixed = gen_p.sel({dim: fixed}) + r.sel({dim: fixed})
        n.model.add_constraints(
            lhs_fixed <= headroom_rhs_fixed, name="reserve_headroom_fixed"
        )

    cap_var = None
    cap_dim = None
    if extendable:
        cap_var = n.model["Generator-p_nom"]
        cap_dim = cap_var.dims[0]
        lhs_ext = (
            gen_p.sel({dim: extendable})
            + r.sel({dim: extendable})
            - cap_var.sel({cap_dim: extendable}) * _dense(p_max_pu[extendable], extendable, gen_p)
        )
        n.model.add_constraints(lhs_ext <= 0, name="reserve_headroom_extendable")

    if committable:
        status_var = n.model["Generator-status"]
        sdim = next(d for d in status_var.dims if d != "snapshot")
        avail = _dense(per_status(n, committable, extendable, p_max_pu), committable, status_var)
        lhs_com = (
            gen_p.sel({dim: committable})
            + r.sel({dim: committable})
            - status_var.sel({sdim: committable}) * avail
        )
        n.model.add_constraints(lhs_com <= 0, name="reserve_headroom_committable")

    # ── Spinning rule: r <= (1 - m) / m * p for a generator with no status variable ──
    spinning_note = ""
    if spinning:
        m_default = _number(reserve_cfg, "minStableLoad", float("nan"))
        linear = [g for g in eligible if g not in committable]
        if linear:
            m_g, own_n = min_stable_loads(n, reserve_cfg, linear, model)
            import xarray as xr

            rho = xr.DataArray(((1.0 - m_g) / m_g).to_numpy(dtype=float), coords=[linear], dims=[dim])
            n.model.add_constraints(
                r.sel({dim: linear}) - gen_p.sel({dim: linear}) * rho <= 0, name="reserve_spinning"
            )
            spinning_note = (f" Spinning rule: r <= (1 - m) / m x p, m = {m_default:g}"
                             + (f" ({own_n} generator(s) with their own {MIN_LOAD_COLUMN})" if own_n else "")
                             + (f"; {len(committable)} committable generator(s) on their status variable" if committable else "")
                             + ".")
        elif committable:
            spinning_note = f" Spinning rule: {len(committable)} committable generator(s) on their status variable."

    # ── Per-unit ceiling: r <= reserve_max_pu * p_nom (generators sheet column) ──
    r_max = max_reserve(n, eligible, model)
    capped = [g for g in eligible if np.isfinite(r_max.get(g, np.nan))]
    if capped:
        import xarray as xr

        free = [g for g in capped if g in extendable and cap_var is not None]
        static = [g for g in capped if g not in free]
        if static:
            ceiling = xr.DataArray((r_max[static] * gens.loc[static, "p_nom"].fillna(0.0)).to_numpy(dtype=float),
                                   coords=[static], dims=[dim])
            n.model.add_constraints(r.sel({dim: static}) <= ceiling, name="reserve_unit_ceiling")
        if free:
            share = xr.DataArray(r_max[free].to_numpy(dtype=float), coords=[free], dims=[cap_dim])
            n.model.add_constraints(r.sel({dim: free}) - cap_var.sel({cap_dim: free}) * share <= 0,
                                    name="reserve_unit_ceiling_extendable")

    # ── Storage units: reserve from standstill, bounded by discharge headroom and stored energy ──
    r_storage = None
    if storage:
        import xarray as xr

        p_dis = n.model["StorageUnit-p_dispatch"]
        soc = n.model["StorageUnit-state_of_charge"]
        sudim = next(d for d in p_dis.dims if d != "snapshot")
        hours = _stated(reserve_cfg, "reserveDurationHours", "storage units hold the reserve, which must last that long")
        su_avail = _dense(
            n.get_switchable_as_dense("StorageUnit", "p_max_pu").reindex(index=snapshots, columns=storage)
            * _activity(n, "storage_units", snapshots, storage),
            storage, p_dis,
        )
        eta = n.storage_units.loc[storage, "efficiency_dispatch"].fillna(1.0).astype(float)
        zero = eta[eta == 0]
        if not zero.empty and hours > 0:
            bad = ", ".join(f"'{s}' (0)" for s in zero.index)
            raise ValueError(f"Cannot compute reserve energy requirement with efficiency_dispatch=0 for StorageUnit: {bad}.")
        per_mw_values = (
            (hours / eta.where(eta != 0, 1.0)).to_numpy(dtype=float)
            if hours > 0
            else np.zeros(len(storage), dtype=float)
        )
        per_mw = xr.DataArray(per_mw_values, coords=[storage], dims=[sudim])
        r_storage = n.model.add_variables(
            lower=0, coords=p_dis.sel({sudim: storage}).labels.coords, name="StorageUnit-r"
        )
        used = p_dis.sel({sudim: storage}) + r_storage
        su_free = [s for s in storage if bool(n.storage_units["p_nom_extendable"].get(s, False))]
        if su_fixed := [s for s in storage if s not in su_free]:
            rated = xr.DataArray(n.storage_units.loc[su_fixed, "p_nom"].fillna(0.0).to_numpy(dtype=float), coords=[su_fixed], dims=[sudim])
            n.model.add_constraints(used.sel({sudim: su_fixed}) <= su_avail.sel({sudim: su_fixed}) * rated, name="reserve_headroom_storage")
        if su_free:
            su_cap = n.model["StorageUnit-p_nom"]
            n.model.add_constraints(used.sel({sudim: su_free}) - su_cap.sel({su_cap.dims[0]: su_free}) * su_avail.sel({sudim: su_free}) <= 0,
                                    name="reserve_headroom_storage_extendable")
        n.model.add_constraints(
            r_storage * per_mw - soc.sel({sudim: storage}) <= 0, name="reserve_energy_storage"
        )

    held = [r] if r is not None else []
    if r_storage is not None:
        held.append(r_storage)
    held += others.get(1, [])
    parts = require(n, reserve_cfg, snapshots, held, eligible, solved, notes, model=model)

    providers_note = "all supply generators" if providers != "thermal" else "thermal generators only"
    if selector:
        providers_note += f" matching {selector}"
    notes.append(
        f"Operating reserve co-optimized: requirement = {' + '.join(parts) or '0 MW'}, "
        f"providers = {providers_note} ({len(eligible)} eligible"
        + (f", {len(storage)} storage unit(s)" if storage else "")
        + ")."
        + spinning_note
        + (f" {len(capped)} generator(s) capped by {MAX_RESERVE_COLUMN}." if capped else "")
        + (f" Missing reserve costs {penalty:g} per MW and hour." if penalty is not None else "")
        + (f" Reserve cost {reserve_cost:g} per MW and hour added to the objective." if reserve_cost > 0 else "")
    )
    products.add(n, reserve_cfg, snapshots, notes, model, solved, others)


@dataclass(frozen=True)
class Part:
    """A product, or one region of it: what has a requirement, a price and a shortfall of its own."""

    suffix: str
    name: str
    cfg: dict[str, Any]
    region: regions.Region | None = None

    def has(self, sheet: str, name: Any) -> bool:
        """Whether a unit is in this part."""
        return self.region is None or self.region.area.has(sheet, name)


def parts_of(product: Any, solved: SolvedReserve | None) -> list[Part]:
    """The parts of a product (:class:`.products.Product`) in the solve that ``solved`` kept: its regions, or the product itself."""
    found = None if solved is None else solved.of(product.suffix).plan
    if found is None:
        return [Part(product.suffix, product.name, product.cfg)]
    return [Part(r.suffix, f"{product.name}, {r.name}", r.cfg, r) for r in found.regions]


def objective_terms(n: pypsa.Network, reserve_cfg: dict[str, Any], solved: SolvedReserve) -> list[dict[str, Any]]:
    """What the reserve added to the objective, at the solution (currency): per product the shortfall penalty and the holding cost."""
    from . import products

    weights = _objective_weights(n, n.snapshots)
    terms = []
    for product in products.of(reserve_cfg):
        of = "" if product.index == 1 else f", {product.name}"
        penalties = [(price, part.suffix) for part in parts_of(product, solved) if (price := shortfall_price(part.cfg)) is not None]
        if penalties:
            terms.append({"label": f"Reserve shortfall{of}", "value": sum(price * float((solved.of(suffix).shortfall(n.snapshots) * weights).sum()) for price, suffix in penalties)})
        if (cost := _number(product.cfg, "reserveCost", 0.0)) > 0:
            flex = product.attr + products.OTHERS
            held = sum(float(t[a].sum(axis=1).mul(weights).sum()) for t, a in (
                (n.generators_t, product.attr), (n.storage_units_t, product.attr), (n.generators_t, flex), (n.links_t, flex),
                (n.links_t, product.attr + products.PLANTS)) if a in t)
            terms.append({"label": f"Reserve holding cost{of}", "value": cost * held})
    return terms


def extract_reserve_results(
    n: pypsa.Network,
    reserve_cfg: dict[str, Any],
    solved: SolvedReserve | None = None,
    model: dict[str, Any] | None = None,
    currency: str = "",
) -> dict[str, Any]:
    """Read back the reserve variable, requirement and price after the solve.

    Returns the ``"reserve"`` payload dict (see module docstring / the
    formulation note above for the underlying LP). ``enabled: False`` with a
    ``note`` when reserves were not configured, not added (no eligible
    generators), or the model doesn't expose a ``Generator-r`` variable
    (e.g. the config was toggled off, or the solve failed before reserves
    were built).

    With more products, ``name`` and ``direction`` say what this one is, and ``products`` holds the same block for each of the others.
    With regions, a block states the sums, and ``regions`` holds the same block for each region (:func:`_by_region`).
    """
    from . import products

    every = products.of(reserve_cfg)
    if len(every) <= 1:
        return _result(n, reserve_cfg, solved, model, currency=currency)
    blocks = [
        {"name": p.name, "direction": "up" if p.up else "down", "responseMinutes": p.minutes,
         "series": p.attr, **_result(n, p.cfg, solved.of(p.suffix) if solved is not None else None, model, p.attr, currency)}
        for p in every
    ]
    return {**blocks[0], "products": blocks[1:]}


def _result(n: pypsa.Network, cfg: dict[str, Any], solved: SolvedReserve | None, model: dict[str, Any] | None, attr: str = "r",
            currency: str = "") -> dict[str, Any]:
    """The block of one product, with its regions when it has some."""
    if not regions.stated(cfg):
        return _extract(n, cfg, solved, model, attr, currency=currency)
    try:
        found = solved.plan if solved is not None else regions.plan(n, cfg, model)
    except ValueError as exc:
        found, why = None, str(exc)
    else:
        why = "it was not added to the solve (see run notes)."
    if found is None:
        return {**_extract(n, {"enabled": False}, None, None), "requirementType": cfg.get("requirementType") or "fraction",
                "note": f"The reserve by region cannot be shown: {why}"}
    return _by_region(n, cfg, found, solved, model, attr, currency)


def _by_region(n: pypsa.Network, cfg: dict[str, Any], found: regions.Plan, solved: SolvedReserve | None, model: dict[str, Any] | None, attr: str,
               currency: str = "") -> dict[str, Any]:
    """A product with regions: ``regions`` has a block for each, ``sharing`` who may hold for whom, and the block itself the sums over them.

    A block of a region also states ``name``, ``receivedMwSeries`` (held elsewhere for it), ``lentMwSeries`` (held there for others) and
    ``heldPriceSeries`` (what a MW held there is paid). There is no price of the sum."""
    blocks = [{"name": r.name, "asks": r.asks, **_extract(n, r.cfg, None if solved is None else _solved_of(solved, r.suffix), model, attr, r, cfg, currency)} for r in found.regions]
    failed = next((b for b in blocks if not b["enabled"]), None)
    if failed is not None:
        return failed

    def total(key: str) -> list[dict[str, Any]]:
        each = [b[key] for b in blocks if b[key]]
        return [{"label": row[0]["label"], "value": float(sum(x["value"] for x in row))} for row in zip(*each)]

    def merged(key: str, name: str, *amounts: str) -> list[dict[str, Any]]:
        out: dict[tuple[str, ...], dict[str, Any]] = {}
        for row in (row for b in blocks for row in b[key]):
            have = out.setdefault((row[name], str(row.get("carrier", "")), str(row.get("component"))), {**row, **dict.fromkeys(amounts, 0.0)})
            for a in amounts:
                have[a] += row[a]
        return sorted(out.values(), key=lambda row: row[amounts[0]], reverse=True)

    missing = [b for b in blocks if b["shortfallMwh"] is not None]
    scarce = {row["label"] for b in blocks for row in b["priceSeries"] if row["value"] > 1e-6}
    priced = any(b["priceSeries"] for b in blocks)
    short = {k: total(k) if k.endswith("Series") else sum(b[k] for b in missing) if missing else None for k in ("shortfallMwSeries", "shortfallMwh", "shortfallCost")}
    hours = n.snapshot_weightings["generators"].to_numpy(dtype=float)
    gone = np.array([row["value"] for row in short["shortfallMwSeries"]] or [0.0] * len(hours))
    prices = {b["shortfallPrice"] for b in missing}
    need, held = total("requirementMwSeries"), total("providedMwSeries")

    def mean(rows: list[dict[str, Any]]) -> float:
        return float(np.mean([r["value"] for r in rows])) if rows else 0.0

    summary = [
        {"label": "Mean reserve requirement", "value": f"{mean(need):,.1f} MW", "detail": f"{sum(b['asks'] for b in blocks)} of {len(blocks)} region(s) ask for reserve"},
        {"label": "Mean reserve provided", "value": f"{mean(held):,.1f} MW", "detail": "a MW held for another region counts once"},
        {"label": "Mean reserve price", "value": "by region" if priced else "not reported", "detail": "each region has its own" if priced else "this run has no shadow prices"},
        {"label": "Scarcity hours", "value": f"{len(scarce)} of {len(hours)}" if priced else "not reported", "detail": "snapshots in which holding the reserve costs something in a region"},
    ]
    if missing:
        summary.append({"label": "Reserve shortfall", "value": f"{short['shortfallMwh']:,.1f} MWh", "detail": f"{float(hours[gone > 0].sum()):,.6g} h, up to {gone.max():,.1f} MW"})
    names = [r.name for r in found.regions]
    sharing = []
    if solved is not None:
        moved = solved.traded_pairs(n.snapshots, len(found.pairs))
        sharing = [{"from": names[a], "to": names[b], "mostMw": mw, "meanMw": float(moved[:, k].mean()), "maxMw": float(moved[:, k].max(initial=0.0))}
                   for k, (a, b, mw) in enumerate(found.pairs)]
    return {
        "enabled": True, "requirementType": blocks[0]["requirementType"] if len({b["requirementType"] for b in blocks}) == 1 else "by region",
        "requirementMwSeries": need, "providedMwSeries": held, "priceSeries": [],
        "byCarrier": merged("byCarrier", "label", "value"), "byGenerator": merged("byGenerator", "name", "meanReserveMw", "meanReservePriceRevenue"),
        "summary": summary, "scarcityHours": len(scarce), "shortfallPrice": prices.pop() if len(prices) == 1 else None, **short,
        "shortfallHours": float(hours[gone > 0].sum()) if missing else None,
        "note": "; ".join(dict.fromkeys(b["note"] for b in blocks if b["note"] and b["asks"])) or None,
        "regionColumn": found.column, "regions": blocks, "sharing": sharing,
    }


def _solved_of(solved: SolvedReserve, suffix: str) -> SolvedReserve:
    return solved.root.of(suffix)


def _held_by_plants(n: pypsa.Network, attr: str, here: Callable[[str, Any], bool]) -> pd.DataFrame:
    """Reserve of plants with operating configurations (MW, by Link) for the series ``attr``: a column for each that held some."""
    from .products import PLANTS

    held = getattr(n.links_t, attr + PLANTS, None)
    if held is None or held.empty:
        return pd.DataFrame(index=n.snapshots, dtype=float)
    return held.loc[:, (held.abs() > _EPS).any() & np.array([here("links", x) for x in held.columns], dtype=bool)].reindex(n.snapshots).fillna(0.0).astype(float)


def _held_by_demand(n: pypsa.Network, attr: str, here: Callable[[str, Any], bool]) -> pd.DataFrame:
    """Reserve of flexible demand (MW at the grid, by resource or site) for the series ``attr``: a column for each that held some."""
    LEGACY_PREFIX = use("utils.LEGACY_PREFIX")

    from .products import OTHERS

    built = {str(b["place"]): str(b["name"]) for b in (n.meta.get("ragnarok_flex_demand") or [] if isinstance(n.meta, dict) else []) if b.get("kind") == "shift"}
    out: dict[str, pd.Series] = {}
    for sheet, frame in (("links", n.links_t), ("generators", n.generators_t)):
        held = getattr(frame, attr + OTHERS, None)
        if held is None or held.empty:
            continue
        for column in held.columns:
            prefix = next((p for p in ("drlink_", "flexlink_", "flexsite_", f"{LEGACY_PREFIX}elastic_") if str(column).startswith(p)), None)
            if prefix is None or not here(sheet, column) or not (held[column].abs() > _EPS).any():  # PyPSA gives every link and generator a column
                continue
            name = str(column)[len(prefix):]
            out[built.get(name, name) if prefix == "drlink_" else name] = held[column].reindex(n.snapshots).fillna(0.0).astype(float)
    return pd.DataFrame(out, index=n.snapshots, dtype=float)


def _extract(
    n: pypsa.Network, reserve_cfg: dict[str, Any], solved: SolvedReserve | None, model: dict[str, Any] | None, attr: str = "r",
    region: regions.Region | None = None, product_cfg: dict[str, Any] | None = None, currency: str = "",
) -> dict[str, Any]:
    """The result block of one product, whose hourly reserve is the series ``attr``; with ``region`` that of one of its regions, and
    ``product_cfg`` is then the product."""
    enabled = bool((reserve_cfg or {}).get("enabled"))
    requirement_type = str((reserve_cfg or {}).get("requirementType", "fraction") or "fraction") if region is None or region.asks else regions.NONE

    def here(sheet: str, name: Any) -> bool:
        return region is None or region.area.has(sheet, name)

    base: dict[str, Any] = {
        "enabled": False,
        "requirementType": requirement_type,
        "requirementMwSeries": [],
        "providedMwSeries": [],
        "priceSeries": [],
        "byCarrier": [],
        "byGenerator": [],
        "summary": [],
        "scarcityHours": 0,
        "shortfallPrice": None,
        "shortfallMwSeries": [],
        "shortfallMwh": None,
        "shortfallHours": None,
        "shortfallCost": None,
        "note": None,
    }
    if not enabled:
        return base

    try:
        # Provision is read from n.generators_t.r, not n.model directly: the
        # variable is named "Generator-r" ("<Component>-<attr>"), so PyPSA's
        # assign_solution() generically persists it there — the same
        # mechanism that persists Generator-p — and unlike n.model it survives
        # across rolling-horizon windows (each window rebuilds n.model from
        # scratch, so a later window's extra_functionality call never sees an
        # earlier window's solved Generator-r).
        plants = _held_by_plants(n, attr, here)
        flex = pd.concat([_held_by_demand(n, attr, here), plants], axis=1)  # everything that is no generator or storage unit
        label_of = {name: str(n.links.at[name, "carrier"]) if name in plants else FLEX_LABEL for name in flex.columns}
        r_t = getattr(n.generators_t, attr, None)
        if region is not None or (solved is not None and solved.used) or flex.shape[1]:  # every reserve may be missing, or held by storage alone
            r_t = pd.DataFrame(index=n.snapshots) if r_t is None else r_t
        elif r_t is None or r_t.empty:
            base["note"] = "Operating reserve was enabled but not added to the solve (see run notes)."
            return base

        snapshots = n.snapshots
        labels = [_snapshot_label(s) for s in snapshots]
        gen_names = [str(g) for g in r_t.columns if g in n.generators.index and here("generators", g)]
        provided = r_t.reindex(index=snapshots, columns=gen_names).fillna(0.0)
        # Storage units that held reserve (includeStorageUnits): StorageUnit-r, persisted the same way.
        rs_t = getattr(n.storage_units_t, attr, None)
        storage_names = [str(s) for s in rs_t.columns if s in n.storage_units.index and here("storage_units", s)] if rs_t is not None and not rs_t.empty else []
        provided_storage = (rs_t.reindex(index=snapshots, columns=storage_names).fillna(0.0)
                            if storage_names else pd.DataFrame(index=snapshots))
        provided_total = provided.sum(axis=1) + (provided_storage.sum(axis=1) if storage_names else 0.0) + flex.sum(axis=1)

        # PyPSA gives ``generators_t.r`` a column for every generator, so who could hold reserve is asked from the solve.
        gens = n.generators
        if solved is not None:
            eligible, requirement = solved.providers, solved.requirement(snapshots)
        else:  # a stored result: the capacities are the chosen ones
            sizes = gens["p_nom_opt"].where(gens["p_nom_extendable"].astype(bool), gens["p_nom"])
            eligible = providers_of_network(n, product_cfg or reserve_cfg, model)
            if region is None:
                requirement = requirement_of_network(n, reserve_cfg, snapshots, model, sizes)
            else:
                requirement = requirement_of_region(n, region, eligible, snapshots, sizes) if region.asks else pd.Series(0.0, index=snapshots)
                eligible = [g for g in eligible if here("generators", g)]

        price_of_missing = shortfall_price(reserve_cfg)
        short = None
        moved = solved.moved(snapshots) if solved is not None and region is not None else None
        # A stored run does not keep what regions hold for each other, so what was missing is not known where they may.
        unknown = region is not None and solved is None and bool((product_cfg or {}).get(regions.SHARING))
        if price_of_missing is not None and (region is None or region.asks) and not unknown:
            short = solved.shortfall(snapshots) if solved is not None else (requirement - provided_total).clip(lower=0.0)
            short = short.where(short > _EPS * requirement.clip(lower=1.0), 0.0)  # below that: solver noise

        requirement_mw_series = [
            {"label": lbl, "value": float(requirement.iloc[i])} for i, lbl in enumerate(labels)
        ]
        provided_mw_series = [
            {"label": lbl, "value": float(provided_total.iloc[i])} for i, lbl in enumerate(labels)
        ]

        # ── Price: dual of the requirement constraint ───────────────────────
        prices = solved.prices(n) if solved is not None else pd.Series(dtype=float)
        paid = solved.held_prices(n).reindex(snapshots).to_numpy(dtype=float) if solved is not None and region is not None else None
        price_by_position = {i: float(prices[t]) for i, t in enumerate(snapshots) if t in prices.index}

        dual_partial = 0 < len(price_by_position) < len(snapshots)
        price_series = [
            {"label": labels[i], "value": price_by_position[i]}
            for i in sorted(price_by_position)
        ]
        price_values: np.ndarray | None = (
            np.array([price_by_position.get(i, np.nan) for i in range(len(snapshots))])
            if price_by_position
            else None
        )
        paid_values = price_values if paid is None or price_values is None else paid

        # ── Per-carrier / per-generator aggregates ──────────────────────────
        carriers = gens["carrier"].reindex(gen_names).fillna("")
        by_carrier_mw: dict[str, float] = {}
        for g in gen_names:
            c = str(carriers.get(g, ""))
            by_carrier_mw[c] = by_carrier_mw.get(c, 0.0) + float(provided[g].mean())
        storage_carriers = (n.storage_units["carrier"].reindex(storage_names).fillna("")
                            if storage_names else pd.Series(dtype=str))
        for s_name in storage_names:
            c = str(storage_carriers.get(s_name, ""))
            by_carrier_mw[c] = by_carrier_mw.get(c, 0.0) + float(provided_storage[s_name].mean())
        for name in flex.columns:
            by_carrier_mw[label_of[name]] = by_carrier_mw.get(label_of[name], 0.0) + float(flex[name].mean())
        by_carrier = [
            {"label": c, "value": v, "color": carrier_color(n, c)}
            for c, v in sorted(by_carrier_mw.items(), key=lambda kv: kv[1], reverse=True)
            if v > 0.0
        ]

        mean_price = float(np.nanmean(price_values)) if price_values is not None and len(price_values) else 0.0
        by_generator = []
        for g in gen_names:
            mean_r = float(provided[g].mean())
            if mean_r <= 0.0:
                continue
            weights = n.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0)
            revenue = 0.0
            if paid_values is not None:
                revenue = float((provided[g].to_numpy() * np.nan_to_num(paid_values) * weights.to_numpy()).sum())
            by_generator.append(
                {
                    "component": "generators",
                    "name": g,
                    "carrier": str(carriers.get(g, "")),
                    "meanReserveMw": mean_r,
                    "meanReservePriceRevenue": revenue,
                }
            )
        for s_name in storage_names:
            mean_r = float(provided_storage[s_name].mean())
            if mean_r <= 0.0:
                continue
            weights = n.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0)
            revenue = 0.0
            if paid_values is not None:
                revenue = float((provided_storage[s_name].to_numpy() * np.nan_to_num(paid_values) * weights.to_numpy()).sum())
            by_generator.append(
                {
                    "component": "storage_units",
                    "name": s_name,
                    "carrier": str(storage_carriers.get(s_name, "")),
                    "meanReserveMw": mean_r,
                    "meanReservePriceRevenue": revenue,
                }
            )
        weights = n.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0).to_numpy()
        by_generator += [
            {"component": "links" if name in plants else None, "name": str(name), "carrier": label_of[name], "meanReserveMw": float(flex[name].mean()),
             "meanReservePriceRevenue": 0.0 if paid_values is None else float((flex[name].to_numpy() * np.nan_to_num(paid_values) * weights).sum())}
            for name in flex.columns if float(flex[name].mean()) > 0.0
        ]
        by_generator.sort(key=lambda row: row["meanReserveMw"], reverse=True)

        eps = 1e-6
        scarcity_hours = (
            int(np.sum(np.nan_to_num(price_values) > eps)) if price_values is not None else 0
        )

        mean_requirement = float(requirement.mean()) if len(requirement) else 0.0
        mean_provided = float(provided_total.mean()) if len(provided_total) else 0.0
        summary = [
            {
                "label": "Mean reserve requirement",
                "value": f"{mean_requirement:,.1f} MW",
                "detail": f"requirement type: {requirement_type}",
            },
            {
                "label": "Mean reserve provided",
                "value": f"{mean_provided:,.1f} MW",
                "detail": f"{len(eligible)} generator(s)"
                + (f" + {len(storage_names)} storage unit(s)" if storage_names else "")
                + (f" + {flex.shape[1] - plants.shape[1]} flexible demand resource(s)" if flex.shape[1] > plants.shape[1] else "")
                + (f" + {plants.shape[1]} plant(s) with configurations" if plants.shape[1] else "") + " may hold it",
            },
            {
                "label": "Mean reserve price",
                "value": "not reported" if price_values is None else f"{currency}{mean_price:,.2f}/MW",
                "detail": "this run has no shadow prices" if price_values is None else "per hour: what one more MW of reserve costs",
            },
            {
                "label": "Scarcity hours",
                "value": "not reported" if price_values is None else f"{scarcity_hours} of {len(snapshots)}",
                "detail": "snapshots in which holding the reserve costs something",
            },
        ]

        shortfall: dict[str, Any] = {}
        if short is not None and price_of_missing is not None:
            hours = n.snapshot_weightings["generators"].reindex(snapshots).fillna(1.0)
            shortfall = {
                "shortfallPrice": price_of_missing,
                "shortfallMwSeries": [{"label": lbl, "value": float(short.iloc[i])} for i, lbl in enumerate(labels)],
                "shortfallMwh": float((short * hours).sum()),
                "shortfallHours": float(hours[short > 0.0].sum()),
                "shortfallCost": price_of_missing * float((short * _objective_weights(n, snapshots)).sum()),
            }
            summary.append(
                {
                    "label": "Reserve shortfall",
                    "value": f"{shortfall['shortfallMwh']:,.1f} MWh",
                    "detail": f"{shortfall['shortfallHours']:,.6g} h, up to {float(short.max()):,.1f} MW, "
                              f"penalty price {price_of_missing:,.6g} per MW and hour",
                }
            )

        note = None
        between: dict[str, Any] = {}
        if region is not None:
            between = {key: [{"label": lbl, "value": float(v)} for lbl, v in zip(labels, values, strict=True)] for key, values in zip(("receivedMwSeries", "lentMwSeries"), moved or ())}
            between["heldPriceSeries"] = [] if paid_values is None else [{"label": lbl, "value": float(v)} for lbl, v in zip(labels, paid_values, strict=True) if not np.isnan(v)]
            for key, label in (("receivedMwSeries", "Mean reserve from other regions"), ("lentMwSeries", "Mean reserve held for other regions")):
                if any(row["value"] > _EPS for row in between.get(key, [])):
                    summary.append({"label": label, "value": f"{np.mean([row['value'] for row in between[key]]):,.1f} MW", "detail": ""})
        if unknown:
            note = "What regions hold for each other is not stored with the run, so the missing reserve is not stated here."
        elif price_values is None:
            note = (
                "Reserve price unavailable: this run has no linopy dual for "
                "reserve_requirement (typical for MILP/committable solves). "
                "Provision (MW) is still reported."
            )
        elif dual_partial:
            note = (
                f"Reserve price covers {len(price_by_position)} of {len(snapshots)} snapshots: the others were not "
                "solved, or their solve has no dual."
            )

        return {
            "enabled": True,
            "requirementType": requirement_type,
            "requirementMwSeries": requirement_mw_series,
            "providedMwSeries": provided_mw_series,
            "priceSeries": price_series,
            "byCarrier": by_carrier,
            "byGenerator": by_generator,
            "summary": summary,
            "scarcityHours": scarcity_hours,
            **{k: base[k] for k in base if k.startswith("shortfall")},
            **shortfall,
            **between,
            "note": note,
        }
    except Exception as exc:
        base["note"] = f"Operating reserve results could not be extracted: {exc}"
        _log.warning("reserve extraction failed: %s", exc)
        return base
