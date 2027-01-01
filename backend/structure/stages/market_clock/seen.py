"""What each actor may see in a step, and the past it is made from.

Three rules keep a value from leaking: the rows here are made from finished days only, a row about an asset, a demand or a project goes
to its owner (or to those who may build it), and :func:`check` applies both to every row, the ones of other parts included.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.exchange.demands import MonthlyUse, Shapes
from backend.app.hook_registry.table import use as from_table

from ..market_dispatch.supply import evaluated_costs

ExchangeError = from_table("exchange.ExchangeError")
is_blank = from_table("exchange.is_blank")
base_demand = from_table("exchange.base_demand")
Plants = from_table("exchange.Plants")
is_named = from_table("exchange.is_named")
market_value = from_table("exchange.market_value")
number = from_table("exchange.number")
project_of = from_table("exchange.project_of")
types = from_table("exchange.types")
window = from_table("exchange.window")
NO = from_table("exchange.NO")
YES = from_table("exchange.YES")
SHARES = from_table("contracts_market.SHARES")
STATE = from_table("contracts_market.STATE")
Worth = from_table("contracts_market.Worth")
at_margin = from_table("contracts_market.at_margin")
PRICES = from_table("contracts_market.PRICES")
Groups = from_table("contracts_market.Groups")
CARBON = from_table("market_ledger.REASONS")
is_on = from_table("rules.is_on")

ALL = "all"
#: Values everyone may see.
PUBLIC = ("price", "sold_mw", "load_forecast", "availability_forecast", "under_construction", "room_mw")
#: About what can still be built of a project, not about the plant that has its name once somebody built a part of it.
OF_PROJECTS = ("needed_price", "expected_price", "buildable_mw")
#: Results: a row about a time that has not ended before the step began is refused.
RESULTS = ("price", "margin", "output", "constrained_mwh", "accepted_mwh", "income", "variable_cost", "output_mw", "sold_mw", "offer_price", "offer_mw",
           "offered_price", "offered_mw", "refused_price_mw", "refused_grid_mw")
#: The offers of everyone, there only while the market publishes them. An owner's own are ``offer_price`` and ``offer_mw``.
OFFERED = ("offered_mw", "offered_price")
#: MW an owner could not sell yesterday: too dear, and held back by the grid. Columns of ``dispatch``.
REFUSED = ("refused_price_mw", "refused_grid_mw")
#: Of them those of one plant by the month.
OF_PLANTS = ("margin", "output", "constrained_mwh", "accepted_mwh", "income", "variable_cost")
#: What an owner learns of an asset, summed over a day, a month or a year.
_SUMS = ("mwh", "accepted", "constrained", "income", "cost")
_MONEY = "currency/MWh"


def empty_past() -> dict[str, Any]:
    """The past of a run that has not begun."""
    return {"day": None, "months": {}, "offers": []}


def published_after(tables: Tables, day: str) -> int | None:
    """Days after which an offer is public by the rules that hold on ``day``; ``None`` = offers are not published.

    ``offers_published`` is yes or no (not stated = no), ``offers_published_after_days`` a whole number, needed with yes.
    """
    said = market_value(tables, "offers_published", {"start": day}, needed=False)
    word = "no" if said is None else said.strip().lower()
    if word not in (*YES, *NO):
        raise ExchangeError(f"RAGNAROK_SimMarket: value of offers_published is {said!r}, not yes or no")
    if word in NO:
        return None
    value = market_value(tables, "offers_published_after_days", {"start": day}, needed=False)
    if value is None:
        raise ExchangeError("RAGNAROK_SimMarket: offers_published is yes, and offers_published_after_days (days from an offer to its publication) is not stated. Enter it under Market > Rules")
    return _days(value)


def _days(value: Any) -> int:
    try:
        days = float(value)
    except ValueError:
        days = 0.0
    if days < 1 or days != int(days):
        raise ExchangeError(f"RAGNAROK_SimMarket: value of offers_published_after_days is {value!r}, not a whole number from 1 up")
    return int(days)


def _keep_offers(tables: Tables, kept: list[Row], today: str) -> list[Row]:
    """Of the offers of past days, those that may still be shown: from the newest one that is public at the longest wait stated."""
    waits = [_days(r["value"]) for r in tables.get("RAGNAROK_SimMarket", []) if r.get("name") == "offers_published_after_days"]
    public = [i for i, o in enumerate(kept) if _is_public(o["made"], max(waits, default=1), today)]
    return kept[public[-1]:] if public else kept


def _is_public(made: str, wait: int, today: str) -> bool:
    return date.fromisoformat(made) + timedelta(days=wait) <= date.fromisoformat(today)


def first_prices(rows: list[Row]) -> bool:
    """Whether there is a price at a time of a day, not only of a month or a year."""
    return any(r.get("name") == "price" and len(str(r.get("time") or "")) > 10 for r in rows)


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


def _all_offers(tables: Tables, step: Row) -> list[Row]:
    """What every generator offered, per snapshot: MW, and the price where there is one."""
    out: list[Row] = []
    times = [t for t, _ in window(tables, step)]
    for r in tables.get("decisions", []):
        if r["kind"] == "offer" and r["step"] == step["step"]:
            for t in times if is_blank(r.get("time")) else [str(r["time"])]:
                out.append(_row(ALL, "offered_mw", r["subject"], t, float(r["quantity"]), "MW"))
                if not is_blank(r.get("price")):
                    out.append(_row(ALL, "offered_price", r["subject"], t, float(r["price"]), _MONEY))
    return out


def _key(place: Any) -> str:
    return "" if is_blank(place) else str(place)


def _accepted(r: Row) -> float:
    """MW the market took. An optimised ST has no schedule without the grid: what runs is what was taken."""
    return float(r["mw"] if is_blank(r.get("market_mw")) else r["market_mw"])


def record_day(past: dict[str, Any], tables: Tables, step: Row, year: int) -> dict[str, Any]:
    """The past with one more finished day: prices, and per asset its output, what was accepted, what the grid held back, income and variable cost.

    A day that stands for several counts as many in the month. A step of several days is what the next one sees as its yesterday, with the sums of all
    its days. Where it lies in two months, prices and MWh go to the month they are in, and money in the shares of the MWh (of the hours when there are none).
    """
    hours = dict(window(tables, step))
    months: dict[str, float] = {}
    for t, h in hours.items():
        months[t[:7]] = months.get(t[:7], 0.0) + h
    weight = float(step["weight"])
    plants = Plants(tables)
    assets: dict[str, dict[str, float]] = {}
    parts: dict[str, dict[str, dict[str, float]]] = {m: {} for m in months}
    for r in tables["dispatch"]:
        h = hours[str(r["snapshot"])] * weight
        market = _accepted(r)
        for a in (part.setdefault(r["asset"], dict.fromkeys(_SUMS, 0.0)) for part in (assets, parts[str(r["snapshot"])[:7]])):
            a["mwh"] += r["mw"] * h
            a["accepted"] += market * h
            a["constrained"] += max(market - r["mw"], 0) * h
    about = {c["contract"]: c.get("subject") for c in tables.get("RAGNAROK_SimContracts", [])}
    owned = set(plants.names())
    for r in tables["ledger"]:
        name = r["subject"] if r["subject"] in owned else about.get(r["subject"])
        if name in assets and name in owned:
            owner = plants.get(name, "ledger").actor
            sign = (r["receiver"] == owner) - (r["payer"] == owner)
            if r["reason"] in ("fuel", "commitment", *CARBON):
                assets[name]["cost"] -= sign * r["amount"]
            else:
                assets[name]["income"] += sign * r["amount"]
    done: dict[str, Any] = {}
    for m, h in months.items():
        month = past["months"].get(m) or {"hours": 0.0, "prices": {}, "assets": {}}
        prices, sums = dict(month["prices"]), dict(month["assets"])
        for r in tables["prices"]:
            if str(r["snapshot"])[:7] == m:
                name = f"{r['name']}|{_key(r.get('place'))}"
                prices[name] = prices.get(name, 0.0) + r["value"] * hours[str(r["snapshot"])] * weight
        for name, whole in assets.items():
            old, a = sums.get(name, dict.fromkeys(_SUMS, 0.0)), whole if len(months) == 1 else _share_of(whole, parts[m].get(name), h / sum(hours.values()))
            sums[name] = {k: old[k] + a[k] for k in a}
        done[m] = {"hours": month["hours"] + h * weight, "prices": prices, "assets": sums}
    kept = {m: v for m, v in past["months"].items() if int(m[:4]) >= year - 1}
    prices_now = [{"name": r["name"], "place": r.get("place"), "snapshot": r["snapshot"], "value": r["value"]} for r in tables["prices"]]
    today = str(step["end"])[:10]
    offers = _offers(tables, step)
    everyone: list[Row] = []
    if any(r.get("name") == "offers_published" and str(r.get("value")).strip().lower() in YES for r in tables.get("RAGNAROK_SimMarket", [])):
        everyone = _keep_offers(tables, past["offers"], today)
        if shown := _all_offers(tables, step):
            everyone = [*everyone, {"made": today, "rows": shown}]
    generators = {r["asset"] for r in tables["state_assets"] if r["component"] == "generators"}
    output = {name: dict.fromkeys(hours, 0.0) for name in owned}
    sold = dict.fromkeys(hours, 0.0)
    refused = [[r["asset"], c, str(r["snapshot"]), float(r[c])] for r in tables["dispatch"] for c in REFUSED if not is_blank(r.get(c))]
    for r in tables["dispatch"]:
        if r["asset"] in output:
            output[r["asset"]][str(r["snapshot"])] = r["mw"]
        if r["asset"] in generators:
            sold[str(r["snapshot"])] += _accepted(r)
    return {"day": {"date": today, "weight": weight, "prices": prices_now, "assets": assets, "offers": offers, "output": output, "sold": sold, "refused": refused},
            "offers": everyone,
            "months": kept | done}


def _share_of(whole: dict[str, float], part: dict[str, float] | None, hours: float) -> dict[str, float]:
    """What a plant did in one month of a step that lies in several. ``hours``: the share of the month in the hours of the step."""
    part = part or dict.fromkeys(_SUMS, 0.0)
    return {k: whole[k] * (part["mwh"] / whole["mwh"] if whole["mwh"] else hours) if k in ("income", "cost") else part[k] for k in _SUMS}


def as_in(past: dict[str, Any], like: int, year: int) -> dict[str, Any]:
    """The past after a year that was not run: its months are those of the year that stands for it."""
    return past | {"months": past["months"] | {f"{year:04d}{m[4:]}": v for m, v in past["months"].items() if int(m[:4]) == like}}


def record_year(past: dict[str, Any], ledger: list[Row], year: int) -> dict[str, Any]:
    """The past with what plants got back or sold for carbon at the end of a year; it lowers their cost of the last month of that year."""
    month = max((m for m in past["months"] if int(m[:4]) == year), default=None)
    rows = [r for r in ledger if r["reason"] in CARBON]
    if month is None or not rows:
        return past
    assets = dict(past["months"][month]["assets"])
    for r in rows:
        if r["subject"] in assets:
            assets[r["subject"]] = assets[r["subject"]] | {"cost": assets[r["subject"]]["cost"] - r["amount"]}
    return past | {"months": past["months"] | {month: past["months"][month] | {"assets": assets}}}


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

    ST: yesterday with the owner's own offers, the newest offers of all that are public, the forecasts of the day, the owner's base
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
            out += _assets(tables, one, day["date"]) + day["offers"] + _yesterday(tables, day)
        today = str(step["start"])[:10]
        wait = published_after(tables, today)
        if wait is not None:
            out += next((o["rows"] for o in reversed(past["offers"]) if _is_public(o["made"], wait, today)), [])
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
        out += _under_construction(tables) + _tariffs(tables, year) + _refunds(tables, year)
    have = {(r["actor"], r["name"], _key(r["item"]), _key(r["time"])) for r in out}
    out += [dict(r) for r in opening if (r["actor"], r["name"], _key(r.get("item")), _key(r.get("time"))) not in have]
    return out


def replaced(opening: list[Row], shown: list[Row]) -> list[str]:
    """The names of the user's opening rows of which the run shows another value for the same actor, item and time."""
    def key(r: Row) -> tuple[Any, ...]:
        return r["actor"], r["name"], _key(r.get("item")), _key(r.get("time"))

    now = {key(r): r["value"] for r in shown}
    return sorted({str(r["name"]) for r in opening if key(r) in now and now[key(r)] != r["value"]})


def _yesterday(tables: Tables, day: dict[str, Any]) -> list[Row]:
    """Output per snapshot to the owner, 0 for a plant that has just come online, what it could not sell, and to all what the generators sold."""
    out = [_row(ALL, "sold_mw", None, t, mw, "MW") for t, mw in day["sold"].items()]
    for r in tables["state_assets"]:
        if r["status"] == "running" and (r["asset"] in day["output"] or r["component"] == "generators"):
            given = day["output"].get(r["asset"]) or dict.fromkeys(day["sold"], 0.0)
            out += [_row(r["actor"], "output_mw", r["asset"], t, mw, "MW") for t, mw in given.items()]
    site = {s["site"]: s["actor"] for s in tables.get("RAGNAROK_SimSites", [])}
    owners = {d["demand"]: site[d["site"]] for d in tables.get("RAGNAROK_SimDemands", [])} | {r["asset"]: r["actor"] for r in tables["state_assets"]}
    return out + [_row(owners[asset], name, asset, t, mw, "MW") for asset, name, t, mw in day.get("refused", []) if asset in owners]


def _tariffs(tables: Tables, year: int) -> list[Row]:
    """The tariff that was found for this year, to the owner of each demand it is for: its mean price per MWh, and what a MW of its highest use costs."""
    found = {(str(r["seller"]), str(r["group"])): r for r in tables.get(PRICES) or [] if int(r["year"]) == year}
    if not found:
        return []
    groups, out = Groups(tables), {}
    for u in tables.get("state_year_use") or []:
        if u.get("contract") and (r := found.get((str(u["seller"]), groups.of(str(u["seller"]), str(u["demand"]), str(u["site"]))))):
            owner, demand = groups.users.actor(str(u["site"])), str(u["demand"])
            out[demand, "tariff"] = _row(owner, "tariff", demand, str(year), float(r["stated"]) + float(r["adder"]), _MONEY)
            out[demand, "tariff_capacity"] = _row(owner, "tariff_capacity", demand, str(year), float(r["capacity_price"]), "currency/MW/year")
    return list(out.values())


def _refunds(tables: Tables, year: int) -> list[Row]:
    """What refunds are worth, to who gets them, the two kinds apart: ``refund_per_mwh`` of a demand lowers the price of a further MWh, ``refund_lump`` comes whatever is used.

    A refund for next year is known when that year begins. One paid at year end is shown as it was for the year before.
    """
    last = {str(r["refund"]): r for r in tables.get(STATE) or [] if int(r["year"]) == year - 1}
    if not last:
        return []
    worth, groups, out = Worth(tables), Groups(tables), []
    drawn: dict[tuple[str, str], list[float]] = {}
    for u in tables.get("state_year_use") or []:
        sums = drawn.setdefault((str(u["demand"]), str(u["site"])), [0.0, 0.0])
        sums[0] += float(u["bill"])
        sums[1] += float(u["mwh"])
    of_demand: dict[str, list[float]] = {}
    for (demand, site), (bill, mwh) in drawn.items():
        if worth and mwh > 0 and (value := worth.per_mwh(demand, site, year, bill / mwh)):
            sums = of_demand.setdefault(demand, [0.0, 0.0])
            sums[0] += value * mwh
            sums[1] += mwh
    home = {str(d["demand"]): str(d["site"]) for d in tables.get("RAGNAROK_SimDemands") or []}
    out += [_row(groups.users.actor(home[d]), "refund_per_mwh", d, str(year), value / mwh, _MONEY) for d, (value, mwh) in of_demand.items() if d in home]
    lumps: dict[tuple[str, str], float] = {}
    for s in tables.get(SHARES) or []:
        r = last.get(str(s["refund"]))
        if r is not None and int(s["year"]) == year - 1 and not at_margin(r["way"], r["pay"]):
            key = (str(s["actor"]), str(year if r["pay"] == "next_year" else year - 1))
            lumps[key] = lumps.get(key, 0.0) + float(s["amount"])
    return out + [_row(actor, "refund_lump", None, time, amount, "currency") for (actor, time), amount in lumps.items()]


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


def _asks_cost(tables: Tables) -> bool:
    """Whether somebody offers by the cost of a plant today."""
    return any((r.get("stage"), r.get("decision")) == ("ST", "offer") and is_on(r) for r in tables.get("RAGNAROK_SimRules", []))


def _own_day(tables: Tables, step: Row, shapes: Shapes, monthly: MonthlyUse) -> list[Row]:
    """Each owner's own demand before anything is moved, and the running cost of its own assets.

    Where somebody offers, the cost is the one the dispatch works out, with what a policy adds for carbon and what modules add for fuel and pollutants.
    """
    owner = {s["site"]: s["actor"] for s in tables.get("RAGNAROK_SimSites", [])}
    site = {d["demand"]: d["site"] for d in tables.get("RAGNAROK_SimDemands", [])}
    out = [_row(owner[site[name]], "base_demand", name, t, mw, "MW")
           for name, use in base_demand(tables, step, shapes, monthly).items() for t, mw in use.items()]
    plants = Plants(tables)
    found = evaluated_costs(tables, step) if _asks_cost(tables) else {}
    times = [t for t, _ in window(tables, step)]
    for name in plants.names():
        plant = plants.get(name, "state_assets")
        if plant.status == "running" and plant.sheet in ("generators", "storage_units", "stores"):
            cost = found.get(name) or {t: plants.running_cost(plant, t) for t in times}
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
        if name in OFFERED:
            wait = published_after(tables, start[:10])
            if wait is None:
                raise ExchangeError(f"{what} is shown, and RAGNAROK_SimMarket says offers are not published (offers_published) on {start[:10]}")
            if len(str(r.get("time") or "")) <= 10 or not _is_public(str(r["time"])[:10], wait, start[:10]):
                raise ExchangeError(f"{what} of {r.get('time')} is shown on {start[:10]}, and offers are public {wait} days after their day")
            continue
        if name in PUBLIC:
            continue
        if name == "capacity_short":
            if actor != ALL and actor != market_value(tables, "operator", step, needed=False):
                raise ExchangeError(f"{what}: only the operator of RAGNAROK_SimMarket or all may see it, not {actor}")
        elif item in owners and not (name in OF_PROJECTS and item in builders):
            if actor != owners[item]:
                raise ExchangeError(f"{what}: only its owner {owners[item]} may see it, not {actor}")
        elif item in builders:
            if actor == ALL or not is_named(builders[item], actor, kinds):
                raise ExchangeError(f"{what}: only an actor that may build it may see it, not {actor}")
        elif name in (*RESULTS, "cost", "base_demand", "needed_price", "expected_price"):
            raise ExchangeError(f"{what} is about nothing in the tables")
