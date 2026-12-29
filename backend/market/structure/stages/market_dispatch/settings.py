"""The market rules of one day, read from ``RAGNAROK_SimMarket``.

A name may have several rows with a ``from_date``: the last one that has begun counts. A rule that is not stated is off. A choice between
methods has no value of its own here: where the calculation needs one that is not stated, it stops and names it (:meth:`Market.chosen`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, NoReturn

import pandas as pd

from backend.app.exchange import Row
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
NO = use("exchange.NO")
RESERVE = use("exchange.RESERVE")
SHEET = use("exchange.SHEET")
YES = use("exchange.YES")
choices = use("exchange.choices")
entry = use("exchange.entry")
find_name = use("exchange.find_name")
limits = use("exchange.limits")
read_time = use("utils.read_time")


@dataclass(frozen=True)
class Market:
    """The rules that a day of dispatch needs. A choice that is not stated is ``None``; :meth:`chosen` asks for one.

    Attributes:
        price_rule: ``uniform`` (one price, set without the grid) or ``zonal`` (a price per bus, set with it).
        offer_rule: ``cost`` or ``offer``: what the units are dispatched by.
        payment_rule: ``market_price`` or ``as_offered``. The ledger pays by it; here it is only checked, and the dispatch is the same under both.
        price_cap: highest price of an offer or a sold reduction (currency/MWh); ``None`` = none.
        price_floor: lowest one (currency/MWh); ``None`` = none.
        offer_above_cap: ``at_cost`` (a unit whose own cost is above the cap may offer up to that cost) or ``refuse``; ``None`` = not stated.
        lookahead_hours: hours solved after the day and not kept (h).
        shortage_value: price of load that is not served (currency/MWh); ``None`` = load must be served.
        shortage_sets_price: whether an hour with a shortage has that price.
        commitment_in_price: ``none``, ``no_load`` or ``no_load_and_start``; ``None`` = not stated.
        price_setters: carriers of the units that may set the price; ``None`` = every generator and every sold reduction, no storage.
        reserve: settings of the reserves module (``reserveConfig``); empty = no reserve.
        reserve_in_market: whether the schedule without the grid holds the reserve too.
        mip_gap: largest relative gap of an on/off problem (0-1); ``None`` = the solver's own.
        missing_offer: ``full`` or ``none``: what a generator gives in an hour for which it states no quantity.
        missing_price: ``refuse`` or ``at_cost``: a generator without an offered price under ``offer_rule = offer``.
        offer_covers: ``all`` (the offered price stands for starts and no-load too) or ``energy`` (they stay beside it, at cost).
        price_setting: ``units``, ``dearest`` or ``balance``: how a ``uniform`` price is found (:mod:`.price`).
        market_schedule_limits: ``none`` or ``links``: whether the schedule without the grid keeps the limits and losses of links between areas.
        fuel_price_rule: ``dearest_used``, ``cheapest_used`` or ``mean_used``: the fuel price of a link with several supplies (:mod:`.units`).
        optimised_price: ``load_mean``, ``plain_mean``, ``highest`` or ``bus`` (that of ``optimised_price_bus``): the one price of an optimised ST under ``uniform``.
        outage_sample: sample of ``RAGNAROK_OutageSamples`` that happens; ``None`` = none.
    """

    price_rule: str
    offer_rule: str | None = None
    payment_rule: str | None = None
    price_cap: float | None = None
    price_floor: float | None = None
    offer_above_cap: str | None = None
    lookahead_hours: float = 0.0
    shortage_value: float | None = None
    shortage_sets_price: bool | None = None
    commitment_in_price: str | None = None
    price_setters: tuple[str, ...] | None = None
    reserve: dict[str, Any] = field(default_factory=dict)
    reserve_in_market: bool = False
    mip_gap: float | None = None
    outage_sample: int | None = None
    optimised_price: str | None = None
    optimised_price_bus: str = ""
    missing_offer: str | None = None
    missing_price: str = "refuse"
    offer_covers: str | None = None
    price_setting: str | None = None
    market_schedule_limits: str = "none"
    fuel_price_rule: str | None = None

    def chosen(self, name: str, why: str) -> Any:
        """The value of a rule the calculation needs now; an ``ExchangeError`` that names it when it is not stated. ``why``: what needs it."""
        value = getattr(self, name)
        return not_stated(name, why) if value is None else value


def not_stated(name: str, why: str) -> NoReturn:
    """Stop: a rule of the market is needed and not stated."""
    allowed = choices(name) or ("yes", "no")
    raise ExchangeError(f"{SHEET}: {name} is not stated, and {why}. Enter it under Market > Rules (a row named {name}: {', '.join(allowed)})")


def date_of(value: Any, where: str) -> pd.Timestamp:
    """A cell as an instant without a time zone."""
    try:
        at = read_time(str(value), where)
    except (ValueError, TypeError):
        raise ExchangeError(f"{where}: {value!r} is not a date") from None
    if at is pd.NaT:
        raise ExchangeError(f"{where}: {value!r} is not a date")
    return at.tz_localize(None) if at.tzinfo else at


def number(value: Any, where: str, *, least: float | None = None, most: float | None = None) -> float:
    """A cell as a finite number within its limits."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ExchangeError(f"{where}: {value!r} is not a number") from None
    if not math.isfinite(out):
        raise ExchangeError(f"{where}: {value!r} is not a number")
    if (least is not None and out < least) or (most is not None and out > most):
        raise ExchangeError(f"{where}: {out:g} must be {f'{least:g} or more' if most is None else f'between {least:g} and {most:g}'}")
    return out


def _word(value: Any, where: str, allowed: tuple[str, ...]) -> str:
    word = str(value).strip().lower()
    if word not in allowed:
        raise ExchangeError(f"{where}: {value!r} must be one of {', '.join(allowed)}")
    return word


def _yes(value: Any, where: str) -> bool:
    return _word(value, where, YES + NO) in YES


def in_force(rows: list[Row], day: pd.Timestamp) -> dict[str, tuple[Any, str]]:
    """``name -> (value, where it is stated)`` of the rules that hold on ``day``."""
    best: dict[str, tuple[pd.Timestamp, Any, str]] = {}
    for i, row in enumerate(rows, start=1):
        name, where = str(row["name"]).strip(), f"{SHEET}, row {i}"
        begins = pd.Timestamp.min if is_blank(row.get("from_date")) else date_of(row["from_date"], f"{where}: from_date")
        if begins <= day and (name not in best or begins >= best[name][0]):
            best[name] = (begins, row["value"], f"{where} ({name}): value")
    return {name: (value, where) for name, (_, value, where) in best.items()}


def reserve_items() -> set[str]:
    """The settings of the reserves module that ``reserve.<item>`` can name."""
    products = use("reserves.products")

    return {*products.FIELDS, "minStableLoad"}


def _reserve(stated: dict[str, tuple[Any, str]]) -> dict[str, Any]:
    """``reserve.<setting>`` and ``reserve.<product>.<setting>`` as the reserves module reads them."""
    reserves = use("reserves.reserves")

    known = reserve_items()
    first: dict[str, Any] = {}
    more: dict[str, dict[str, Any]] = {}
    for name, (value, where) in stated.items():
        if not name.startswith(RESERVE):
            continue
        product, _, key = name[len(RESERVE):].rpartition(".")
        if key not in known:
            raise ExchangeError(f"{where}: the reserve has no setting {key!r}. It has {', '.join(sorted(known))}")
        text = str(value).strip().lower()
        read = True if text in ("true", "yes") else False if text in ("false", "no") else value
        (more.setdefault(product, {"name": product}) if product else first)[key] = read
    if not first and not more:
        return {}
    for cfg, label in ((first, RESERVE), *((c, f"{RESERVE}{n}.") for n, c in more.items())):
        kind = cfg.get("requirementType")
        if kind is None:
            raise ExchangeError(f"{SHEET}: state {label}requirementType")
        if kind in ("fraction", "both") and "fraction" not in cfg:
            raise ExchangeError(f"{SHEET}: {label}requirementType is {kind}, so state {label}fraction")
    out = {**first, "enabled": True, **({"products": list(more.values())} if more else {})}
    try:
        reserves.validate_reserve_config(out)
    except ValueError as exc:
        raise ExchangeError(f"{SHEET}: {exc}") from exc
    return out


def unknown(rows: list[Row]) -> list[str]:
    """The names no part of the market reads, in the order of the sheet: a rule that is misspelt does nothing."""
    names = (str(r.get("name")).strip() for r in rows if not is_blank(r.get("name")))
    return list(dict.fromkeys(n for n in names if find_name(n) is None))


def read(rows: list[Row], day: pd.Timestamp, priced: bool = True) -> Market:
    """The rules on ``day``. Names of other parts of the simulation (settlement) are left alone; :func:`unknown` finds those of no part.

    ``priced``: prices are made, so ``price_rule`` must be stated. A plan of the outages or of the use of storage makes none.
    """
    stated = in_force(rows, day)

    def get(name: str) -> tuple[Any, str] | None:
        entry(name)  # a name no user is shown must not be read
        return stated.get(name)

    if (rule := get("price_rule")) is None and priced:
        raise ExchangeError(f"{SHEET}: price_rule is not stated for {day.date()}")
    found: dict[str, Any] = {"price_rule": "" if rule is None else _word(*rule, choices("price_rule"))}
    if v := get("offer_rule"):
        found["offer_rule"] = _word(*v, choices("offer_rule"))
    if v := get("payment_rule"):
        found["payment_rule"] = _word(*v, choices("payment_rule"))
        if found["payment_rule"] == "as_offered" and found.get("offer_rule") != "offer":
            raise ExchangeError(f"{v[1]}: as_offered needs offer_rule = offer. Under offer_rule = cost nobody offers a price that could be paid")
    for name in ("price_cap", "price_floor"):
        if v := get(name):
            found[name] = number(*v)
    if v := get("offer_above_cap"):
        found["offer_above_cap"] = _word(*v, choices("offer_above_cap"))
    if None not in (cap := found.get("price_cap"), floor := found.get("price_floor")) and floor > cap:
        raise ExchangeError(f"{SHEET}: price_floor {floor:g} is above price_cap {cap:g}")
    if v := get("lookahead_hours"):
        found["lookahead_hours"] = number(*v, **limits("lookahead_hours"))
    if v := get("shortage_value"):
        found["shortage_value"] = number(*v, **limits("shortage_value"))
    if v := get("shortage_sets_price"):
        found["shortage_sets_price"] = _yes(*v)
    if v := get("optimised_price"):
        found["optimised_price"] = _word(*v, choices("optimised_price"))
    if v := get("optimised_price_bus"):
        found["optimised_price_bus"] = str(v[0]).strip()
    if v := get("missing_offer"):
        found["missing_offer"] = _word(*v, choices("missing_offer"))
    if v := get("missing_price"):
        found["missing_price"] = _word(*v, choices("missing_price"))
    if v := get("offer_covers"):
        found["offer_covers"] = _word(*v, choices("offer_covers"))
    if v := get("price_setting"):
        found["price_setting"] = _word(*v, choices("price_setting"))
    if v := get("market_schedule_limits"):
        found["market_schedule_limits"] = _word(*v, choices("market_schedule_limits"))
        if found["market_schedule_limits"] == "links" and found.get("price_setting") == "balance":
            raise ExchangeError(f"{v[1]}: links and price_setting = balance do not go together. With limits between areas the balance of each area has a value of its own, "
                                "so there is no single one. Use price_rule = zonal for a price per bus")
    if v := get("fuel_price_rule"):
        found["fuel_price_rule"] = _word(*v, choices("fuel_price_rule"))
    if v := get("commitment_in_price"):
        found["commitment_in_price"] = _word(*v, choices("commitment_in_price"))
    if v := get("price_setters"):
        found["price_setters"] = tuple(c.strip() for c in str(v[0]).split(",") if c.strip())
    if v := get("reserve_in_market"):
        found["reserve_in_market"] = _yes(*v)
    if v := get("mip_gap"):
        found["mip_gap"] = number(*v, **limits("mip_gap"))
    if v := get("outage_sample"):
        found["outage_sample"] = int(number(*v, **limits("outage_sample")))
    return Market(**found, reserve=_reserve(stated))
