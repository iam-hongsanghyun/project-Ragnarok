r"""More reserve products next to the first one: upward and downward, each with its own requirement, response time and duration.

``reserveConfig`` itself is product 1, upward, as :mod:`.reserves` describes it. ``reserveConfig.products`` lists the others. Every product has its
own reserve variables, requirement, price and shortfall. What a unit can give is shared: the rows here bind the sum over the products it holds.
Without a list, and without a response time for product 1, nothing here is added and the problem is the one of :mod:`.reserves`.

Algorithm:
    Upward products :math:`k \in U`, downward products :math:`k \in D`. A generator has its headroom once, and the room down to its minimum once:

    $$ p_{g,t} + \sum_{k \in U} r_{k,g,t} \le P_g\,\overline p_{g,t}, \qquad p_{g,t} - \sum_{k \in D} r_{k,g,t} \ge P_g\,\underline p_{g,t} $$
    ASCII: p[g,t] + sum_up r[k,g,t] <= P[g]*pmax[g,t];  p[g,t] - sum_down r[k,g,t] >= P[g]*pmin[g,t]

    A committable unit has its status :math:`u_{g,t}`: :math:`p - \sum_D r \ge P\,\underline p\,u`, and for a size chosen here
    :math:`p - \sum_D r \ge P\,\underline p - M(1-u)` and :math:`\ge 0`. Its spinning products obey
    :math:`p + \sum_{U,spin} r \le P\,\overline p\,u`; one that is not spinning may be held by a unit that is off.
    ASCII: p - sum_down r >= P*pmin*u;  p + sum_up_spinning r <= P*pmax*u

    **Response time** :math:`T_k` (min). What is called within :math:`T` minutes must come out of one ramp, so for every stated time :math:`T`

    $$ \sum_{k \in U:\,T_k \le T} r_{k,g,t} \le \rho^{up}_g\,\frac{T}{60}\,P_g, \qquad \sum_{k \in D:\,T_k \le T} r_{k,g,t} \le \rho^{down}_g\,\frac{T}{60}\,P_g $$
    ASCII: sum over products with T[k] <= T of r[k,g,t] <= ramp[g]*T/60*P[g]

    :math:`\rho`: ramp rate (share of :math:`P_g` per hour), from ``RAGNAROK_TimeUnits``, else ``ramp_limit_up`` / ``_down`` (per snapshot) over the
    length of a snapshot. A column value of 1 or more only says that a unit crosses its range within a snapshot: no rate is known. A unit without
    a rate has no ramp row; its ``reserve_max_pu`` then bounds the sum of all products of a direction. For a unit with a rate, ``reserve_max_pu``
    bounds the products without a response time.

    **Spinning rule** for a unit without a status: with an on-share :math:`u`, :math:`m P u \le p - \sum_D r` and :math:`p + \sum_U r \le P u`, so

    $$ m_g \sum_{k \in U,spin} r_{k,g,t} + \sum_{k \in D,spin} r_{k,g,t} \le (1 - m_g)\,p_{g,t} $$
    ASCII: m*sum_up r + sum_down r <= (1 - m)*p      (with no downward product this is the row of :mod:`.reserves`)

    **Storage units** (:math:`h_k`: hours product :math:`k` must last, :math:`E_s`: energy capacity, :math:`\underline p_s`: ``p_min_pu``, 0 or below):

    $$ p^{dis}_{s,t} + \sum_U r_{k,s,t} \le P_s \overline p_{s,t}, \qquad \sum_U h_k\,r_{k,s,t} / \eta^{dis}_s \le e_{s,t} $$
    $$ \sum_D r_{k,s,t} \le p^{dis}_{s,t} + P_s\,|\underline p_{s,t}| - p^{sto}_{s,t}, \qquad
       \sum_D h_k\,r_{k,s,t} \le (E_s - e_{s,t}) / \eta^{sto}_s + \min_D(h_k)\,p^{dis}_{s,t} $$
    ASCII: pdis + sum_up r <= P*pmax;  sum_up h*r/eta_dis <= e;  sum_down r <= pdis + P*|pmin| - psto;  sum_down h*r <= (E - e)/eta_sto + min(h)*pdis

    Down is less discharge and more charging. Less discharge needs no room in the store, more charging does.

    Units: :math:`p, r, P, M` in MW; :math:`e, E` in MWh; :math:`h` in h; :math:`T` in min; :math:`\rho` per hour; :math:`\overline p, \underline p, m, \eta, u` per unit.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import regions
from . import reserves as base

time_units = use("network_engine.time_units")

#: The fields of a product. The minimum stable load belongs to the units, so it is stated once, for all products.
FIELDS = ("name", "direction", "requirementType", "fraction", "requirementMw", "windError", "solarError", "responseMinutes", "reserveDurationHours",
          "providers", "providerSelector", "spinning", "includeStorageUnits", "includeFlexDemand", "flexDemandNames", "reserveCost", "shortfallPrice",
          *regions.FIELDS)
#: ``ctx.state`` key: other modules that hold reserve, as ``fn(n, snapshots, products, notes) -> {index of the product: [variables in MW]}``.
#: They run after the rows of their own module are in the model. Their variables are named ``<Component>-<attr of the product>`` + :data:`OTHERS`.
STATE_PROVIDERS = "reserveProviders"
#: A provider that is no flexible demand has an attribute ``is_plant`` and names its variables with :data:`PLANTS` instead.
OTHERS = "_flex"
PLANTS = "_plant"
DIRECTIONS = ("up", "down")
FIRST_NAME = "Reserve"


@dataclass(frozen=True)
class Product:
    """One reserve product.

    Attributes:
        index: 1 for ``reserveConfig`` itself, then the position in ``products`` + 2.
        name: as the results show it.
        up: upward, or downward.
        cfg: its fields, in the form of ``reserveConfig``.
    """

    index: int
    name: str
    up: bool
    cfg: dict[str, Any] = field(compare=False)

    @property
    def attr(self) -> str:
        """Name of the hourly series of the reserve a unit holds: ``generators-r``, ``generators-r2``, ..."""
        return "r" if self.index == 1 else f"r{self.index}"

    @property
    def suffix(self) -> str:
        """Of the names of its rows in the model."""
        return "" if self.index == 1 else f"_{self.index}"

    @property
    def minutes(self) -> float | None:
        """Response time, or ``None``."""
        value = self.cfg.get("responseMinutes")
        return None if value in (None, "") else float(value)

    @property
    def hours(self) -> float:
        """How long a storage unit must be able to give it."""
        return base._number(self.cfg, "reserveDurationHours", 1.0)

    @property
    def spinning(self) -> bool:
        return bool(self.cfg.get("spinning"))


def of(reserve_cfg: dict[str, Any] | None) -> list[Product]:
    """All products of a run, the first one included; none when the reserve is off."""
    cfg = reserve_cfg or {}
    if not cfg.get("enabled"):
        return []
    first = {k: v for k, v in cfg.items() if k != "products"}
    return [Product(1, str(cfg.get("name") or FIRST_NAME), True, first)] + [
        Product(i, str(p["name"]).strip(), p["direction"] == "up",
                {"requirementType": "fixed", **{k: v for k, v in p.items() if v is not None}, "enabled": True,
                 "minStableLoad": cfg.get("minStableLoad"), base.PRODUCT_MARK: True})
        for i, p in enumerate(cfg.get("products") or [], start=2)
    ]


def validate_products(reserve_cfg: dict[str, Any]) -> None:
    """Refuse a list of products that cannot be honoured as written (``ValueError``, naming the product)."""
    products = reserve_cfg.get("products")
    if products in (None, []):
        return
    if not isinstance(products, list) or not all(isinstance(p, dict) for p in products):
        raise ValueError("reserveConfig.products must be a list of products.")
    names = {str(reserve_cfg.get("name") or FIRST_NAME).strip().lower()}
    for i, p in enumerate(products, start=1):
        name = str(p.get("name") or "").strip()
        where = f"reserveConfig.products, product {i}" + (f" ({name})" if name else "")
        if not name:
            raise ValueError(f"{where}: give it a name.")
        if name.lower() in names:
            raise ValueError(f"{where}: another product has this name.")
        names.add(name.lower())
        if unknown := sorted(set(p) - set(FIELDS)):
            raise ValueError(f"{where}: unknown field(s) {', '.join(unknown)}. The fields are {', '.join(FIELDS)}.")
        if p.get("direction") not in DIRECTIONS:
            raise ValueError(f"{where}: direction must be up or down, got {p.get('direction')!r}.")
        kind = p.get("requirementType") or "fixed"
        if kind in ("fraction", "both") and p.get("fraction") in (None, ""):
            raise ValueError(f"{where}: requirementType {kind} needs fraction.")
        if p["direction"] == "down" and kind in ("largestUnit", "both"):
            raise ValueError(f"{where}: the largest unit is an upward requirement. Use fraction or fixed for a downward product.")
    for product in of(reserve_cfg)[1:]:
        try:
            base.validate_reserve_config(product.cfg)
        except ValueError as exc:
            raise ValueError(f"reserveConfig.products, {product.name}: {str(exc).replace('reserveConfig.', '')}") from None


Provider = Callable[[pypsa.Network, Any, list[Product], list[str]], dict[int, list[Any]]]


@dataclass
class Held:
    """The variables of one product: who holds it, and how much (MW)."""

    product: Product
    gens: list[str]
    storage: list[str]
    r: Any = None
    r_storage: Any = None


def ask(n: pypsa.Network, snapshots: Any, reserve_cfg: dict[str, Any], notes: list[str], providers: list[Provider]) -> dict[int, list[Any]]:
    """The reserve variables that other modules add to ``n.model``, by the index of the product."""
    out: dict[int, list[Any]] = {}
    products = of(reserve_cfg)
    for provider in providers:
        for index, variables in provider(n, snapshots, products, notes).items():
            out.setdefault(index, []).extend(variables)
    if all(getattr(p, "is_plant", False) for p in providers) and (named := [p.name for p in products if str(p.cfg.get("flexDemandNames") or "").strip() and p.cfg.get("includeFlexDemand")]):
        raise ValueError(f"{', '.join(named)}: flexDemandNames names flexible demand, but this run has none.")
    return out


def add(n: pypsa.Network, reserve_cfg: dict[str, Any], snapshots: Any, notes: list[str], model: dict[str, Any] | None,
        solved: base.SolvedReserve | None, others: dict[int, list[Any]] | None = None) -> None:
    """Add every product after the first to ``n.model``, which holds the first, and the rows by which they share the units.

    ``others``: what other modules hold of each product (:func:`ask`)."""
    products = of(reserve_cfg)
    if len(products) == 1 and products[0].minutes is None:
        return
    gen_p = n.model["Generator-p"]
    dim = _dim(gen_p)
    all_held = []
    for product in products:
        try:
            more = (others or {}).get(product.index, [])
            gens, storage = base.who_can_hold(n, product.cfg, model, bool(more))
            held = Held(product, gens, storage)
            if product.index == 1:
                held.r = n.model["Generator-r"] if gens else None
                held.r_storage = n.model["StorageUnit-r"] if storage else None
            else:
                if gens:
                    held.r = n.model.add_variables(lower=0, coords=gen_p.sel({dim: gens}).labels.coords, name=f"Generator-{product.attr}")
                if storage:
                    p_dis = n.model["StorageUnit-p_dispatch"]
                    held.r_storage = n.model.add_variables(lower=0, coords=p_dis.sel({_dim(p_dis): storage}).labels.coords, name=f"StorageUnit-{product.attr}")
                parts = base.require(n, product.cfg, snapshots, [*(v for v in (held.r, held.r_storage) if v is not None), *more], gens, solved, notes, product.suffix, model)
                notes.append(_said(product, parts, held))
        except ValueError as exc:
            raise ValueError(f"{product.name}: {exc}") from None
        all_held.append(held)
    rows = _Rows(n, snapshots, reserve_cfg, model, all_held)
    rows.generators()
    rows.storage()


def _said(product: Product, parts: list[str], held: Held) -> str:
    penalty = base.shortfall_price(product.cfg)
    return (
        f"Reserve product {product.name} ({'up' if product.up else 'down'}): requirement = {' + '.join(parts) or '0 MW'}, "
        f"{len(held.gens)} generator(s)" + (f" and {len(held.storage)} storage unit(s)" if held.storage else "") + " may hold it"
        + (f", within {product.minutes:g} min" if product.minutes is not None else "") + "."
        + (f" Missing reserve costs {penalty:g} per MW and hour." if penalty is not None else "")
    )


def _dim(variable: Any) -> str:
    return next(d for d in variable.dims if d != "snapshot")


def ramp_per_hour(n: pypsa.Network, snapshots: Any, names: list[str], up: bool) -> pd.DataFrame:
    """Ramp rate (share of capacity per hour, snapshot x generator); NaN where none is known."""
    attr = "ramp_limit_up" if up else "ramp_limit_down"
    step, _ = time_units.step_hours(n)
    typed = n.get_switchable_as_dense("Generator", attr).reindex(index=snapshots, columns=names).astype(float)
    rate = (typed / step).where(typed < 1.0 - base._EPS)
    for row in (n.meta.get(time_units.META_KEY) or []) if isinstance(n.meta, dict) else []:
        if row["component"] == "generators" and row["attribute"] == attr and row["name"] in names:
            rate[row["name"]] = float(row["value"]) * time_units.RATE_UNITS[row["unit"]]
    return rate


class _Rows:
    """The rows that bind the products of one unit together."""

    def __init__(self, n: pypsa.Network, snapshots: Any, reserve_cfg: dict[str, Any], model: dict[str, Any] | None, held: list[Held]) -> None:
        self.n, self.snapshots, self.cfg, self.model, self.held = n, snapshots, reserve_cfg, model, held
        self.count = 0

    def _add(self, row: Any, what: str) -> None:
        self.count += 1
        self.n.model.add_constraints(row, name=f"reserve_shared_{what}_{self.count}")

    @staticmethod
    def _total(held: list[Held], names: list[str], storage: bool = False, times: Any = None) -> Any:
        """Sum of the reserve of ``held`` by unit; ``times``: a factor per product."""
        terms = []
        for h in held:
            var = h.r_storage if storage else h.r
            picked = var.sel({_dim(var): names})
            terms.append(1.0 * picked if times is None else times(h) * picked)
        return sum(terms[1:], terms[0])

    @staticmethod
    def _groups(held: list[Held], names: Iterator[str] | list[str], storage: bool = False) -> list[tuple[list[Held], list[str]]]:
        """Units with the same products form a group: ``[(products, names)]``."""
        out: dict[tuple[int, ...], list[str]] = {}
        members = [set(h.storage if storage else h.gens) for h in held]
        for name in names:
            if combo := tuple(i for i, m in enumerate(members) if name in m):
                out.setdefault(combo, []).append(name)
        return [([held[i] for i in combo], group) for combo, group in out.items()]

    @staticmethod
    def _first_only(held: list[Held]) -> bool:
        """The rows of :mod:`.reserves` hold for product 1 by itself."""
        return [h.product.index for h in held] == [1]

    def _bound(self, frame: pd.DataFrame, names: list[str]) -> tuple[Any, Any]:
        """``frame`` (share of capacity) times the capacity: ``(expression in the capacity variables or None, MW as numbers or None)``.

        ``names`` are all of a given size, or all sized by the run."""
        p, gens = self.n.model["Generator-p"], self.n.generators
        if self._sized(names[0]):
            cap = self.n.model["Generator-p_nom"]
            return cap.sel({cap.dims[0]: names}) * base._dense(frame, names, p), None
        return None, base._dense(frame[names] * gens.loc[names, "p_nom"].fillna(0.0), names, p)

    def _sized(self, name: str) -> bool:
        return bool(self.n.generators["p_nom_extendable"].get(name, False))

    def _split(self, names: list[str]) -> list[list[str]]:
        """``names`` with a given size, and those the run sizes; groups that are empty are left out."""
        return [g for g in ([x for x in names if not self._sized(x)], [x for x in names if self._sized(x)]) if g]

    def _below(self, lhs: Any, frame: pd.DataFrame, names: list[str], what: str) -> None:
        """``lhs <= frame * capacity``."""
        variable, number = self._bound(frame, names)
        self._add(lhs <= number if variable is None else lhs - variable <= 0, what)

    def _in_maintenance(self, names: list[str], frame: pd.DataFrame, status: str = "") -> tuple[list[str], Any]:
        """``(names, frame * capacity that PyPSA's own maintenance takes out)`` for those of ``names`` that have it, all of one kind.

        ``status``: ``"fixed"`` or ``"module"`` for units that count by their status there."""
        c = self.n.components["generators"]
        own = [g for g in names if g in c.maintainables.intersection(c.active_assets)]
        if not own:
            return [], None
        gens, p, m = self.n.generators, self.n.model["Generator-p"], self.n.model
        share = gens.loc[own, "maintenance_pu"].astype(float)
        if self._sized(own[0]) and status != "module":
            out = m["Generator-maintenance_capacity"]
        else:
            share = share * gens.loc[own, "p_nom_mod" if status == "module" else "p_nom"].fillna(0.0)
            out = m["Generator-maintenance_status" if status else "Generator-maintenance"]
        return own, out.sel({_dim(out): own}) * base._dense(frame[own] * share, own, p)

    def _taken(self, lhs: Any, names: list[str], frame: pd.DataFrame, status: str = "") -> Any:
        """``lhs`` plus what maintenance takes from the bound ``frame * capacity`` on the other side."""
        own, out = self._in_maintenance(names, frame, status)
        return lhs if not own else lhs + (out if own == names else out.reindex({_dim(self.n.model["Generator-p"]): names}, fill_value=0))

    def generators(self) -> None:
        """Headroom, room down, ramp within the response time, ceiling and spinning rule of the generators."""
        n = self.n
        names = [g for g in n.generators.index if any(g in h.gens for h in self.held)]
        if not names:
            return
        activity = base._activity(n, "generators", self.snapshots, names)
        self.p_max, self.p_min = (n.get_switchable_as_dense("Generator", a).reindex(index=self.snapshots, columns=names) * activity for a in ("p_max_pu", "p_min_pu"))
        self.p = n.model["Generator-p"]
        self.dim = _dim(self.p)
        self.committed = base.committed(n, names)
        self.ceiling = base.max_reserve(n, names, self.model)
        for up in (True, False):
            for held, group in self._groups([h for h in self.held if h.product.up == up], names):
                if up and not self._first_only(held):
                    self._headroom(held, group)
                if not up:
                    self._room_down(held, group)
                self._ramp(held, group, up)
        self._spinning(names)

    def _headroom(self, held: list[Held], group: list[str]) -> None:
        for part in self._split(group):
            self._below(self._taken(self.p.sel({self.dim: part}) + self._total(held, part), part, self.p_max), self.p_max, part, "headroom")
        spinning = [h for h in held if h.product.spinning]
        on = [g for g in group if g in self.committed]
        if spinning and on:
            for part in self._kinds(on):
                freed = base.per_status(self.n, part, [g for g in part if self._sized(g)], self.p_max)
                lhs = self.p.sel({self.dim: part}) + self._total(spinning, part) - self._status(part) * base._dense(freed, part, self.p)
                kind = "module" if self._modular(part[0]) else "" if self._sized(part[0]) else "fixed"
                self._add((self._taken(lhs, part, self.p_max, kind) if kind else lhs) <= 0, "headroom_on")

    def _status(self, names: list[str]) -> Any:
        status = self.n.model["Generator-status"]
        return status.sel({_dim(status): names})

    def _modular(self, name: str) -> bool:
        return float(self.n.generators["p_nom_mod"].get(name, 0.0) or 0.0) > 0.0

    def _kinds(self, names: list[str]) -> list[list[str]]:
        """Committable units by how their status counts: given size, modules, size chosen here."""
        kinds: dict[str, list[str]] = {}
        for g in names:
            kinds.setdefault("module" if self._modular(g) else "sized" if self._sized(g) else "fixed", []).append(g)
        return list(kinds.values())

    def _room_down(self, held: list[Held], group: list[str]) -> None:
        gens = self.n.generators
        for part in self._split([g for g in group if g not in self.committed]):
            lhs = self._total(held, part) - self.p.sel({self.dim: part})
            own, out = self._in_maintenance(part, self.p_min)
            if own:
                lhs = lhs - (out if own == part else out.reindex({self.dim: part}, fill_value=0))
            variable, number = self._bound(self.p_min, part)
            self._add(lhs <= -1.0 * number if variable is None else lhs + variable <= 0, "room_down")
        for part in self._kinds([g for g in group if g in self.committed]):
            lhs = self._total(held, part) - self.p.sel({self.dim: part})
            module, sized = self._modular(part[0]), self._sized(part[0])
            own, out = self._in_maintenance(part, self.p_min, "module" if module else "" if sized else "fixed")
            low = lhs if not own else lhs - (out if own == part else out.reindex({self.dim: part}, fill_value=0))
            if sized and not module:
                big = base._dense(pd.DataFrame(base.big_m_of(self.n, part), index=self.snapshots), part, self.p)
                variable, _ = self._bound(self.p_min, part)
                self._add(low + variable + self._status(part) * big <= big, "room_down_on")
                self._add(lhs <= 0, "room_down_zero")
            else:
                lowest = self.p_min[part] * gens.loc[part, "p_nom_mod" if module else "p_nom"].fillna(0.0)
                self._add(low + self._status(part) * base._dense(lowest, part, self.p) <= 0, "room_down_on")

    def _ramp(self, held: list[Held], group: list[str], up: bool) -> None:
        rate = ramp_per_hour(self.n, self.snapshots, group, up)
        known = [g for g in group if rate[g].notna().all()]
        for minutes in sorted({h.product.minutes for h in held if h.product.minutes is not None}):
            within = [h for h in held if h.product.minutes is not None and h.product.minutes <= minutes]
            reach = rate * minutes / 60.0
            for part in self._split([g for g in known if (reach[g] < 1.0).any()]):
                self._below(self._total(within, part), reach, part, "ramp")
        capped = [g for g in group if np.isfinite(self.ceiling[g])]
        share = pd.DataFrame(np.tile(self.ceiling[group].to_numpy(dtype=float), (len(self.snapshots), 1)), index=self.snapshots, columns=group)
        for some, names in (([h for h in held if h.product.minutes is None], [g for g in capped if g in known]), (held, [g for g in capped if g not in known])):
            if some and not self._first_only(some):
                for part in self._split(names):
                    self._below(self._total(some, part), share, part, "ceiling")

    def _spinning(self, names: list[str]) -> None:
        spinning = [h for h in self.held if h.product.spinning]
        for held, group in self._groups(spinning, [g for g in names if g not in self.committed]):
            if self._first_only(held):
                continue
            import xarray as xr

            m, _ = base.min_stable_loads(self.n, self.cfg, group, self.model)
            load = xr.DataArray(m.to_numpy(dtype=float), coords=[group], dims=[self.dim])
            self._add(self._total(held, group, times=lambda h, load=load: load if h.product.up else 1.0) - self.p.sel({self.dim: group}) * (1.0 - load) <= 0, "spinning")

    def storage(self) -> None:
        """Power and energy of the storage units."""
        import xarray as xr

        n = self.n
        names = [s for s in n.storage_units.index if any(s in h.storage for h in self.held)]
        if not names:
            return
        units = n.storage_units
        dis, sto, soc = (n.model[f"StorageUnit-{a}"] for a in ("p_dispatch", "p_store", "state_of_charge"))
        dim = _dim(dis)
        activity = base._activity(n, "storage_units", self.snapshots, names)
        p_max, p_min = (n.get_switchable_as_dense("StorageUnit", a).reindex(index=self.snapshots, columns=names) * activity for a in ("p_max_pu", "p_min_pu"))
        eta_dis, eta_sto = (units.loc[names, a].fillna(1.0).astype(float) for a in ("efficiency_dispatch", "efficiency_store"))
        for attr, ser in (("efficiency_dispatch", eta_dis), ("efficiency_store", eta_sto)):
            zero = ser[ser == 0]
            if not zero.empty:
                bad = ", ".join(f"'{s}' (0)" for s in zero.index)
                raise ValueError(f"Cannot compute reserve energy requirement with {attr}=0 for StorageUnit: {bad}.")
        sized = units["p_nom_extendable"].astype(bool)

        def capacity(frame: pd.DataFrame, part: list[str]) -> Any:
            """``frame * capacity``, as an expression or as numbers."""
            if sized[part[0]]:
                cap = n.model["StorageUnit-p_nom"]
                return cap.sel({cap.dims[0]: part}) * base._dense(frame, part, dis)
            return base._dense(frame[part] * units.loc[part, "p_nom"].fillna(0.0), part, dis)

        for up in (True, False):
            for held, group in self._groups([h for h in self.held if h.product.up == up], names, storage=True):
                if up and self._first_only(held):
                    continue
                for part in ([s for s in group if not sized[s]], [s for s in group if sized[s]]):
                    if not part:
                        continue
                    pick = {dim: part}
                    total = self._total(held, part, storage=True)
                    lasting = self._total(held, part, storage=True, times=lambda h: h.product.hours)

                    def flat(values: pd.Series, part: list[str] = part) -> Any:
                        return xr.DataArray(values[part].to_numpy(dtype=float), coords=[part], dims=[dim])

                    if up:
                        rows = [(total + dis.sel(pick), capacity(p_max, part), "storage_headroom"), (lasting * flat(1.0 / eta_dis) - soc.sel(pick), None, "storage_energy")]
                    else:
                        shortest = min(h.product.hours for h in held)
                        room = pd.DataFrame(1.0, index=self.snapshots, columns=part) * (units.loc[part, "max_hours"].astype(float) / eta_sto[part])
                        rows = [
                            (total - dis.sel(pick) + sto.sel(pick), capacity(-p_min, part), "storage_down"),
                            (lasting + soc.sel(pick) * flat(1.0 / eta_sto) - shortest * dis.sel(pick), capacity(room, part), "storage_room"),
                        ]
                    for lhs, bound, what in rows:
                        self._add(lhs <= 0 if bound is None else lhs - bound <= 0 if sized[part[0]] else lhs <= bound, what)
