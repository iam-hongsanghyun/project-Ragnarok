"""One day of the market, valued for one set of decisions after another.

Algorithm:
    $$\\Pi_a(m) = \\frac{1}{w}\\Big(\\sum_{r:\\,to_r = a} A_r(m) - \\sum_{r:\\,from_r = a} A_r(m)\\Big)$$
    ASCII: payoff[a](m) = ( sum of the payments to a - sum of the payments from a ) / w
    m: markups of the companies (currency/MWh), A: payments of the day in the ledger (currency), w: days the simulated day stands for (-)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_clock import pack
from ..market_clock.calendar import plan
from ..market_clock.parts import resolve
from ..market_clock.runner import Simulation, figures
from ..market_clock.settings import missing, simulated
from ..market_clock.state import opening

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
market_value = use("exchange.market_value")
window = use("exchange.window")
choices = use("exchange.choices")
net_payments = use("market_ledger.net_payments")


@dataclass(frozen=True)
class Source:
    """The inputs of a day: the sheets and settings of the simulation and the state before it. ``run``: the stored run, blank = the opening state."""

    sheets: Tables
    settings: dict[str, Any]
    state: dict[str, Any]
    day: str
    run: str = ""


def from_opening(sheets: Tables, settings: dict[str, Any], day: str) -> Source:
    """A day of the project with its opening state, as if nothing had been decided before."""
    if "ST" not in simulated(settings):
        raise ExchangeError("stages: the game is about one day of ST, and ST is not simulated in the settings of the market run")
    if gaps := [g for g in missing(settings) if not g.startswith("actors ")]:
        raise ExchangeError("settings of the market run (Structure > Stages > Actor market): " + "; ".join(gaps))
    at = next((i for i, e in enumerate(plan(sheets, settings)) if e.stage == "ST" and e.start[:10] <= day <= e.end[:10]), None)
    if at is None:
        raise ExchangeError(f"day: {day or 'blank'} is no simulated day of the settings of the market run")
    return Source(sheets, settings, opening(sheets) | {"next": at}, day)


class Day:
    """The day of a source, which can be done with any decisions."""

    def __init__(self, source: Source) -> None:
        settings = source.settings | {"actors": pack.NAME}
        self._sim = Simulation(source.sheets, settings, resolve(source.sheets, pack.NAME), source.run or "game", source.state)
        self.given = self._sim.ask_day()
        self.step: Row = self.given["step"][0]
        if market_value(source.sheets, "offer_rule", self.step, choices("offer_rule"), needed=False) != "offer":
            raise ExchangeError("RAGNAROK_SimMarket: offer_rule is not offer, so units are dispatched by their cost and a markup changes nothing")

    def value(self, decisions: list[Row]) -> tuple[Tables, dict[str, float], dict[str, Any]]:
        """The tables of the day with these decisions, what each actor earns, and figures of the whole system."""
        tables = self._sim.try_day(decisions)
        weight = float(self.step["weight"])
        return tables, {a: v / weight for a, v in net_payments(tables["ledger"]).items()}, self._figures(tables)

    def _figures(self, tables: Tables) -> dict[str, Any]:
        """Mean price by place (currency/MWh), evaluated cost of the actual dispatch (currency) and load not served (MWh)."""
        hours = dict(window(tables, self.step))
        blank = any(r["mw"] and is_blank(r.get("cost")) for r in tables["dispatch"])  # then nobody knows the sum
        cost = None if blank else sum(r["mw"] * (r.get("cost") or 0.0) * hours[str(r["snapshot"])] + (r.get("commitment_cost") or 0.0) for r in tables["dispatch"])
        lost = sum(r["actual"] * hours[str(r["snapshot"])] for r in tables.get("shortage", []) if r["what"] == "load")
        return {"price": figures(tables, self.step)["price"], "cost": cost, "lost_mwh": lost}

    def at_cost(self, decisions: list[Row], dispatch: list[Row]) -> list[Row]:
        """The same decisions with every offer at the evaluated cost of its generator, hour by hour."""
        cost = {(r["asset"], str(r["snapshot"])): r.get("cost") for r in dispatch}
        times = [t for t, _ in window(self.given, self.step)]
        out: list[Row] = []
        for d in decisions:
            if d["kind"] != "offer":
                out.append(d)
                continue
            for t in times if is_blank(d.get("time")) else [str(d["time"])]:
                if is_blank(cost.get((d["subject"], t))):
                    raise ExchangeError(f"dispatch: no cost of {d['subject']} at {t}")
                out.append(d | {"time": t, "price": cost[d["subject"], t]})
        return out


def rounded(value: float, to: float | None) -> float:
    """A payoff at the resolution that is stated; without one only the noise of binary fractions goes (the ledger is exact to 6 digits of MW)."""
    return float(np.round(value, 6) if to is None else np.round(value / to) * to)
