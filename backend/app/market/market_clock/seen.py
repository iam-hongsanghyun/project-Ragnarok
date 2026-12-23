"""What each actor may see in a step, and the past it is made from.

Three rules keep a value from leaking: the rows here are made from finished days only, a row about an asset, a demand or a project goes
to its owner (or to those who may build it), and :func:`check` applies both to every row, the ones of other parts included.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from ..exchange import ExchangeError, Row, Tables, is_blank
from ..exchange.demands import MonthlyUse, Shapes, base_demand
from ..exchange.lookups import (
    Plants,
    is_named,
    market_value,
    number,
    project_of,
    types,
    window,
)

ALL = "all"
#: Values everyone may see.
PUBLIC = ("price", "load_forecast", "availability_forecast", "under_construction")
#: Results: a row about a time that has not ended before the step began is refused.
RESULTS = ("price", "margin", "output", "constrained_mwh", "accepted_mwh", "income", "variable_cost", "offer_price", "offer_mw")
#: An owner's own; to others only when ``publish_offers`` says so.
OFFERS = ("offer_price", "offer_mw")
#: What an owner learns of an asset, summed over a day, a month or a year.
_SUMS = ("mwh", "accepted", "constrained", "income", "cost")
_MONEY = "currency/MWh"


def empty_past() -> dict[str, Any]:
    """The past of a run that has not begun."""
    return {"day": None, "months": {}, "offers": []}


def publish_days(tables: Tables, day: str) -> int | None:
    """Days after which the offers made on ``day`` are public (``publish_offers``); ``None`` = never, also when the rule is not stated."""
    value = market_value(tables, "publish_offers", {"start": day}, needed=False)
    if value is None or value == "none":
        return None
    try:
        days = float(value)
    except ValueError:
        days = 0.0
    if days < 1 or days != int(days):
        raise ExchangeError(f"RAGNAROK_SimMarket: value of publish_offers is {value!r}, not none or a whole number of days from 1 up")
    return int(days)


def _offers(tables: Tables, step: Row) -> list[Row]:
    """The offers of the step, with their makers: price and MW per hour, or once for the whole day."""
    day = str(step["start"])[:10]
    out: list[Row] = []
    for r in tables.get("decisions", []):
        if r["kind"] in ("offer", "sell_reduction") and r["step"] == step["step"]:
            time = day if is_blank(r.get("time")) else str(r["time"])
            out.append(_row(r["actor"], "offer_mw", r["subject"], time, float(r["quantity"]), "MW"))
            if not is_blank(r.get("price")):
                out.append(_row(r["actor"], "offer_price", r["subject"], time, float(r["price"]), _MONEY))
    return out


def _key(place: Any) -> str:
    return "" if is_blank(place) else str(place)


def record_day(past: dict[str, Any], tables: Tables, step: Row, year: int) -> dict[str, Any]:
    """The past with one more finished day: prices, and per asset its output, what was accepted, what the grid held back, income and variable cost.

    A day that stands for several counts as many in the month.
    """
    hours = dict(window(tables, step))
    weight = float(step["weight"])
    plants = Plants(tables)
    assets: dict[str, dict[str, float]] = {}
    for r in tables["dispatch"]:
        a = assets.setdefault(r["asset"], dict.fromkeys(_SUMS, 0.0))
        h = hours[str(r["snapshot"])] * weight
        a["mwh"] += r["mw"] * h
        a["accepted"] += r["market_mw"] * h
        a["constrained"] += max(r["market_mw"] - r["mw"], 0) * h
    about = {c["contract"]: c.get("subject") for c in tables.get("RAGNAROK_SimContracts", [])}
    owned = set(plants.names())
    for r in tables["ledger"]:
        name = r["subject"] if r["subject"] in owned else about.get(r["subject"])
        if name in assets and name in owned:
            owner = plants.get(name, "ledger").actor
            sign = (r["receiver"] == owner) - (r["payer"] == owner)
            if r["reason"] in ("fuel", "commitment"):
                assets[name]["cost"] -= sign * r["amount"]
            else:
                assets[name]["income"] += sign * r["amount"]
    month = dict(past["months"].get(str(step["start"])[:7]) or {"hours": 0.0, "prices": {}, "assets": {}})
    prices = dict(month["prices"])
    for r in tables["prices"]:
        name = f"{r['name']}|{_key(r.get('place'))}"
        prices[name] = prices.get(name, 0.0) + r["value"] * hours[str(r["snapshot"])] * weight
    sums = dict(month["assets"])
    for name, a in assets.items():
        old = sums.get(name, dict.fromkeys(_SUMS, 0.0))
        sums[name] = {k: old[k] + a[k] for k in a}
    month = {"hours": month["hours"] + sum(hours.values()) * weight, "prices": prices, "assets": sums}
    kept = {m: v for m, v in past["months"].items() if int(m[:4]) >= year - 1}
    prices_now = [{"name": r["name"], "place": r.get("place"), "snapshot": r["snapshot"], "value": r["value"]} for r in tables["prices"]]
    today = str(step["start"])[:10]
    offers = _offers(tables, step)
    wait = publish_days(tables, today) if offers else None
    later = [o for o in past["offers"] if o["public"] > today]  # the others were shown today
    if wait is not None:
        later.append({"public": str(date.fromisoformat(today) + timedelta(days=wait)), "rows": [r | {"actor": ALL} for r in offers]})
    return {"day": {"date": today, "weight": weight, "prices": prices_now, "assets": assets, "offers": offers}, "offers": later,
            "months": kept | {str(step["start"])[:7]: month}}


def _row(actor: str, name: str, item: Any, time: Any, value: float, unit: str) -> Row:
    return {"actor": actor, "name": name, "item": item, "time": time, "value": value, "unit": unit}


def _assets(tables: Tables, assets: dict[str, dict[str, float]], time: str, per_mw: bool = False) -> list[Row]:
    """What an owner learns of its asset: margin, output, accepted energy, what the grid held back, income and variable cost.

    An asset that made nothing has a margin of 0.
    """
    out: list[Row] = []
    owned = {r["asset"]: r for r in tables["state_assets"]}
    for name, a in assets.items():
        if name not in owned:
            continue
        owner, money = owned[name]["actor"], a["income"] - a["cost"]
        if per_mw:
            mw = float(owned[name]["mw"])
            margin, unit = (money / mw if mw else 0.0), "currency/MW/year"
        else:
            margin, unit = (money / a["mwh"] if a["mwh"] else 0.0), _MONEY
        out += [_row(owner, "margin", name, time, margin, unit), _row(owner, "output", name, time, a["mwh"], "MWh"),
                _row(owner, "constrained_mwh", name, time, a["constrained"], "MWh"), _row(owner, "accepted_mwh", name, time, a["accepted"], "MWh"),
                _row(owner, "income", name, time, a["income"], "currency"), _row(owner, "variable_cost", name, time, a["cost"], "currency")]
    return out


def _mean_prices(sums: dict[str, float], hours: float, time: str) -> list[Row]:
    return [_row(ALL, "price", key.split("|", 1)[1] or None, time, total / hours, _MONEY)
            for key, total in sums.items() if key.split("|", 1)[0] in ("smp", "zone")]


def gather(tables: Tables, step: Row, past: dict[str, Any], opening: list[Row], shapes: Shapes, monthly: MonthlyUse) -> list[Row]:
    """The ``seen`` rows of a step.

    ST: yesterday with the owner's own offers, offers that have become public since the day before, the forecasts of the day, the owner's base
    demand and running cost. MT: the finished months since January of last year.
    LT: last year, and what is being built. ``opening``: the user's rows from before the run, used in its first year.
    """
    year = int(str(step["start"])[:4])
    out: list[Row] = []
    if step["stage"] == "ST":
        if past["day"] is not None:
            day = past["day"]
            out += [_row(ALL, "price", None if is_blank(r["place"]) else r["place"], r["snapshot"], r["value"], _MONEY)
                    for r in day["prices"] if r["name"] in ("smp", "zone")]
            one = {n: {k: v / day["weight"] for k, v in a.items()} for n, a in day["assets"].items()}
            out += _assets(tables, one, day["date"]) + day["offers"]
        out += [r for o in past["offers"] if o["public"] <= str(step["start"])[:10] for r in o["rows"]]
        out += _forecasts(tables, step) + _own_day(tables, step, shapes, monthly)
    elif step["stage"] == "MT":
        for month in sorted(m for m in past["months"] if m < str(step["start"])[:7]):
            m = past["months"][month]
            out += _mean_prices(m["prices"], m["hours"], month) + _assets(tables, m["assets"], month)
    else:
        months = [m for k, m in past["months"].items() if int(k[:4]) == year - 1]
        if months:
            prices: dict[str, float] = {}
            assets: dict[str, dict[str, float]] = {}
            for m in months:
                for k, v in m["prices"].items():
                    prices[k] = prices.get(k, 0.0) + v
                for n, a in m["assets"].items():
                    old = assets.get(n, {k: 0.0 for k in a})
                    assets[n] = {k: old[k] + a[k] for k in a}
            out += _mean_prices(prices, sum(m["hours"] for m in months), str(year - 1)) + _assets(tables, assets, str(year - 1), per_mw=True)
        out += _under_construction(tables)
    have = {(r["actor"], r["name"], _key(r["item"]), _key(r["time"])) for r in out}
    out += [dict(r) for r in opening if (r["actor"], r["name"], _key(r.get("item")), _key(r.get("time"))) not in have]
    return out


def _under_construction(tables: Tables) -> list[Row]:
    projects = {p["project"]: p for p in tables.get("RAGNAROK_SimProjects", [])}
    sums: dict[str, float] = {}
    for r in tables["state_assets"]:
        project = project_of(r, projects)
        if r["status"] in ("waiting", "building") and project is not None:
            carrier = str(projects[project]["carrier"])
            sums[carrier] = sums.get(carrier, 0.0) + float(r["mw"])
    return [_row(ALL, "under_construction", c, None, mw, "MW") for c, mw in sums.items()]


def _forecasts(tables: Tables, step: Row) -> list[Row]:
    """The user's forecasts for the day. Without a forecast sheet there is none: the actual values are not used in its place."""
    times = {t for t, _ in window(tables, step)}
    buses = {str(b["name"]) for b in tables.get("buses", [])}
    load_bus = {str(r["name"]): str(r["bus"]) for r in tables.get("loads", [])}
    sums: dict[tuple[str, str], float] = {}
    out: list[Row] = []
    for i, r in enumerate(tables.get("RAGNAROK_ForecastLoad", []), start=1):
        if str(r["snapshot"]) in times:
            for name in r:
                if name == "snapshot":
                    continue
                bus = name if name in buses else load_bus.get(name)
                if bus is None:
                    raise ExchangeError(f"RAGNAROK_ForecastLoad: column {name} is neither a bus nor a load")
                key = (bus, str(r["snapshot"]))
                sums[key] = sums.get(key, 0.0) + number("RAGNAROK_ForecastLoad", i, r, name)
    out += [_row(ALL, "load_forecast", bus, t, mw, "MW") for (bus, t), mw in sums.items()]
    for i, r in enumerate(tables.get("RAGNAROK_ForecastAvailability", []), start=1):
        if str(r["snapshot"]) in times:
            out += [_row(ALL, "availability_forecast", n, str(r["snapshot"]), number("RAGNAROK_ForecastAvailability", i, r, n), "0-1")
                    for n in r if n != "snapshot"]
    return out


def _own_day(tables: Tables, step: Row, shapes: Shapes, monthly: MonthlyUse) -> list[Row]:
    """Each owner's own demand before anything is moved, and the running cost of its own assets."""
    owner = {s["site"]: s["actor"] for s in tables.get("RAGNAROK_SimSites", [])}
    site = {d["demand"]: d["site"] for d in tables.get("RAGNAROK_SimDemands", [])}
    out = [_row(owner[site[name]], "base_demand", name, t, mw, "MW")
           for name, use in base_demand(tables, step, shapes, monthly).items() for t, mw in use.items()]
    plants = Plants(tables)
    for name in plants.names():
        plant = plants.get(name, "state_assets")
        if plant.status == "running" and plant.sheet in ("generators", "storage_units", "stores"):
            cost = {t: plants.running_cost(plant, t) for t, _ in window(tables, step)}
            if len(set(cost.values())) == 1:
                cost = {"": next(iter(cost.values()))}
            out += [_row(plant.actor, "cost", name, t or None, c, _MONEY) for t, c in cost.items()]
    return out


def check(tables: Tables, step: Row, rows: list[Row]) -> None:
    """Stop when a row shows an actor something it may not see, or a result that is not past yet."""
    kinds = types(tables)
    owners = {r["asset"]: r["actor"] for r in tables.get("state_assets", [])}
    sites = {s["site"]: s["actor"] for s in tables.get("RAGNAROK_SimSites", [])}
    owners |= {d["demand"]: sites.get(d["site"]) for d in tables.get("RAGNAROK_SimDemands", [])}
    builders = {p["project"]: p.get("actor") for p in tables.get("RAGNAROK_SimProjects", [])}
    start = str(step["start"])
    for i, r in enumerate(rows, start=1):
        actor, name, item = r["actor"], r["name"], r.get("item")
        what = f"seen, row {i}: {name}" + ("" if is_blank(item) else f" of {item}")
        if actor != ALL and actor not in kinds:
            raise ExchangeError(f"{what}: {actor} is not an actor")
        if name in RESULTS and not is_blank(r.get("time")) and str(r["time"]) >= start[:len(str(r["time"]))]:
            raise ExchangeError(f"{what} is about {r['time']}, which is not over when step {step['step']} begins")
        if name in PUBLIC or (name in OFFERS and _is_public(tables, start, r)):
            continue
        if name == "capacity_short":
            if actor != ALL and actor != market_value(tables, "operator", step, needed=False):
                raise ExchangeError(f"{what}: only the operator of RAGNAROK_SimMarket or all may see it, not {actor}")
        elif item in owners:
            if actor != owners[item]:
                raise ExchangeError(f"{what}: only its owner {owners[item]} may see it, not {actor}")
        elif item in builders:
            if actor == ALL or not is_named(builders[item], actor, kinds):
                raise ExchangeError(f"{what}: only an actor that may build it may see it, not {actor}")
        elif name in (*RESULTS, "cost", "base_demand", "needed_price", "expected_price"):
            raise ExchangeError(f"{what} is about nothing in the tables")


def _is_public(tables: Tables, start: str, row: Row) -> bool:
    """Whether the offer in ``row`` may be known to all when the step begins, by the rule of the day it was made on."""
    if is_blank(row.get("time")):
        return False
    try:
        made = date.fromisoformat(str(row["time"])[:10])
    except ValueError:
        return False
    wait = publish_days(tables, str(made))
    return wait is not None and made + timedelta(days=wait) <= date.fromisoformat(start[:10])
