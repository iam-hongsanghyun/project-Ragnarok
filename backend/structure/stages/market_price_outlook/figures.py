r"""An outlook as figures: the price by place, by time of day and by hour, which plant sets it, and what each technology sells.

Algorithm:
    With the hours :math:`H_t = w_d h_t` a snapshot stands for (h), the price :math:`\lambda` (currency/MWh), the available power :math:`\bar P`, the market
    schedule :math:`p^M` and the actual output :math:`p^A` (all MW):

    $$ \bar\lambda = \frac{\sum_t H_t \lambda_t}{\sum_t H_t}, \qquad sold = \frac{\sum_t H_t p^M_t}{\sum_t H_t \bar P_t}, \qquad curtailed = \frac{\sum_t H_t (p^M_t - p^A_t)^+}{\sum_t H_t p^M_t} $$
    ASCII: mean = sum(H*lambda)/sum(H);  sold = sum(H*pM)/sum(H*Pmax);  curtailed = sum(H*max(pM - pA, 0))/sum(H*pM)

    Under ``uniform`` the dispatch says who set the price. Under ``zonal`` the price of a bus is a dual, so the plant is found by its offer: one that runs and
    offers that price, first one that could give more or less, then one at the same bus. None fits where a storage, a ramp, the reserve or a loop of the grid sets it.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .ahead import OutlookFound

is_blank = use("exchange.is_blank")
snapshot_hours = use("exchange.snapshot_hours")
History = use("project_finance.History")

#: MW and currency/MWh below which two numbers are the same.
_EPS = 1e-4
SHORTAGE, OTHER = "shortage", ""


def _round(value: float) -> float:
    return round(float(value), 6)


def _hours(tables: Tables, found: OutlookFound) -> dict[str, float]:
    """Hours each snapshot of the outlook stands for."""
    base = {str(r["snapshot"])[4:]: snapshot_hours(r, i) for i, r in enumerate(tables.get("snapshots") or [], start=1) if str(r["snapshot"])[:4] == f"{found.decided:04d}"}
    weight = {str(r["start"])[:10]: float(r["weight"]) for r in found.tables["step"]}
    return {t: base[t[4:]] * weight[t[:10]] for t in {str(r["snapshot"]) for r in found.tables["prices"]}}


def _setters(prices: pd.DataFrame, dispatch: pd.DataFrame, bus: dict[str, str], short: set[tuple[str, str]]) -> pd.Series:
    """The plant that sets each zonal price, ``shortage`` or nothing."""
    running = dispatch[(dispatch["mw"] > _EPS) & dispatch["offer_price"].notna()]
    by_time = {t: rows for t, rows in running.groupby("snapshot")}
    out = []
    for r in prices.itertuples():
        rows = by_time.get(r.snapshot)
        fit = rows[(rows["offer_price"] - r.value).abs() <= _EPS * max(1.0, abs(r.value))] if rows is not None else None
        if (r.place, r.snapshot) in short and (fit is None or fit.empty):
            out.append(SHORTAGE)
        elif fit is None or fit.empty:
            out.append(OTHER)
        else:
            free = fit["mw"] < fit["available_mw"] - _EPS
            here = fit["asset"].map(bus) == r.place
            out.append(str(fit.assign(_free=free, _here=here).sort_values(["_free", "_here", "asset"], ascending=[False, False, True])["asset"].iloc[0]))
    return pd.Series(out, index=prices.index, dtype=object)


def _where(tables: Tables, fleet: list[Row]) -> tuple[dict[str, str], dict[str, str], dict[str, float]]:
    """Bus, carrier and MW of every asset."""
    places = {name: (b, c) for name, (b, c) in History(tables | {"state_assets": fleet}).plants.items()}
    for sheet, column in (("storage_units", "bus"), ("stores", "bus"), ("links", "bus1")):
        for r in tables.get(sheet) or []:
            places.setdefault(str(r.get("name")), (str(r.get(column)), "" if is_blank(r.get("carrier")) else str(r["carrier"])))
    size = {str(a["asset"]): float(a["mw"]) for a in fleet if a["status"] == "running"}
    return {k: v[0] for k, v in places.items()}, {k: v[1] for k, v in places.items()}, size


def _technologies(dispatch: pd.DataFrame, carrier: dict[str, str], size: dict[str, float]) -> list[Row]:
    out = []
    d = dispatch.assign(carrier=dispatch["asset"].map(carrier).fillna(""), lost=(dispatch["market_mw"] - dispatch["mw"]).clip(lower=0.0), sold=dispatch["market_mw"].clip(lower=0.0))
    for name, rows in d.groupby("carrier"):
        could, sold, given, lost = (float((rows[c].fillna(0.0) * rows["hours"]).sum()) for c in ("available_mw", "sold", "mw", "lost"))
        out.append({"carrier": name, "mw": _round(sum(size.get(a, 0.0) for a in rows["asset"].unique())), "available_mwh": _round(could), "sold_mwh": _round(sold), "output_mwh": _round(given),
                    "sold_share": _round(sold / could) if could > 0 else None, "curtailed_share": _round(lost / sold) if sold > 0 else None})
    return sorted(out, key=lambda r: -r["sold_mwh"])


def _year(tables: Tables, found: OutlookFound, year: int, hours: dict[str, float], hourly: bool) -> dict[str, Any]:
    mark = f"{year:04d}"
    prices = pd.DataFrame([r for r in found.tables["prices"] if r["name"] in ("smp", "zone") and str(r["snapshot"])[:4] == mark])
    dispatch = pd.DataFrame([r for r in found.tables["dispatch"] if str(r["snapshot"])[:4] == mark])
    bus, carrier, size = _where(tables, found.fleets[year])
    for frame in (prices, dispatch):
        frame["snapshot"] = frame["snapshot"].astype(str)
        frame["hours"] = frame["snapshot"].map(hours)
    prices["place"] = [None if is_blank(p) else str(p) for p in prices["place"]] if "place" in prices else None
    lost = [r for r in found.shortage if r["what"] == "load" and str(r["snapshot"])[:4] == mark]
    zonal = prices["name"] == "zone"
    by = prices["set_by"].where(prices["set_by"].notna(), OTHER).astype(object) if "set_by" in prices else pd.Series(OTHER, index=prices.index, dtype=object)
    if zonal.any():
        by[zonal] = _setters(prices[zonal], dispatch, bus, {(str(r["name"]), str(r["snapshot"])) for r in lost if float(r["actual"]) > 0})
    prices["set_by"] = by
    prices["part"] = prices["value"] * prices["hours"]
    prices["clock"] = prices["snapshot"].str[11:16]
    places, clock, setters = [], [], []
    for place, rows in prices.groupby("place", dropna=False, sort=False):
        name, total = None if is_blank(place) else str(place), float(rows["hours"].sum())
        places.append({"place": name, "mean": _round(rows["part"].sum() / total), "lowest": _round(rows["value"].min()), "highest": _round(rows["value"].max()), "hours": _round(total)})
        for time, part in rows.groupby("clock"):
            clock.append({"place": name, "time": time, "mean": _round(part["part"].sum() / part["hours"].sum())})
        for who, part in rows.groupby("set_by"):
            setters.append({"place": name, "asset": who, "carrier": carrier.get(who, ""), "hours": _round(part["hours"].sum()), "share": _round(part["hours"].sum() / total),
                            "mean": _round(part["part"].sum() / part["hours"].sum())})
    out: dict[str, Any] = {
        "year": year, "projects": found.years[year], "days": sum(str(r["start"])[:4] == mark for r in found.tables["step"]),
        "prices": places, "by_time": clock, "set_by": sorted(setters, key=lambda r: (str(r["place"] or ""), -r["share"])),
        "technologies": _technologies(dispatch, carrier, size),
        "shortage_mwh": _round(sum(float(r["actual"]) * hours[str(r["snapshot"])] for r in lost)),
    }
    if hourly:
        out["hourly"] = [{"snapshot": r.snapshot, "place": None if is_blank(r.place) else r.place, "price": _round(r.value), "set_by": r.set_by, "hours": _round(r.hours)} for r in prices.itertuples()]
    return out


def figures(tables: Tables, found: OutlookFound, *, hourly: bool = False) -> list[dict[str, Any]]:
    """The figures of every year looked at. ``tables`` are those the outlook was made from; ``hourly`` adds the price of each snapshot."""
    hours = _hours(tables, found)
    return [_year(tables, found, year, hours, hourly) for year in found.fleets]
