"""EV fleets on the log of demand (:mod:`backend.app.log`): the charging load added to the demand series, and the fleets as storage units.

The charging load is computed from the original demand (:mod:`.ev_movement`). The fleets are rows of their own; their entry takes them out again.

Algorithm (charging load):
    $$ d'_{c,t} = d_{c,t} + h_c \\, n_t + w_c \\, m_t $$
    ASCII: new = demand + home_share * home_mw + work_share * work_mw, rounded to 6 decimals.

    d: demand of load c at snapshot t (MW); h_c, w_c: share of load c in the home and the workplace charging (1); n_t, m_t: charging of the whole fleet (MW).
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book, Entry

from . import ev_movement, fleet

kinds = use("log_app.kinds")
store = use("log_app.store")

FUNCTION, SOURCE = "demand", "Electric vehicles"
LOAD, FLEETS = "ev_load", "ev_fleets"


#: Shapes of an entry written before the profiles had to be stated: it holds none, and going back in the log has to work out the numbers it wrote.
_BEFORE = {"home_profile": tuple(1.0 if h >= 22 or h < 6 else 0.1 for h in range(24)), "work_profile": tuple(1.0 if 9 <= h <= 17 else 0.05 for h in range(24))}


def _effect(values: np.ndarray, amount: float, p: dict[str, Any]) -> np.ndarray:
    night, day, _energy = ev_movement.charging_mw(p["stamps"], p["fleet_size"], p["kwh_per_vehicle_day"], p["home_charging_share"], p["step_hours"],
                                                  *(tuple(p.get(k) or shape) for k, shape in _BEFORE.items()))
    home, work = (amount if p[key] is None else p[key].get(p["name"], 0.0) for key in ("home_shares", "work_shares"))
    return np.round(np.nan_to_num(values, nan=0.0) + home * night + work * day, 6)


def _undo(book: Book, entry: Entry) -> None:
    before = book.model()
    after, removed = fleet.remove_rows(before)
    if entry.parameters.get("carrier"):
        after["carriers"] = [r for r in after.get("carriers") or [] if str(r.get("name")) != fleet.CARRIER]
        removed = {**removed, "carriers": []}
    for sheet in removed:
        book.put(sheet, after.get(sheet))


kinds.register(LOAD, _effect, lambda p: f"+ charging of {p['fleet_size']:,.10g} vehicles, {p['kwh_per_vehicle_day']:g} kWh a day each")
kinds.register(FLEETS, lambda v, _a, _p: v, lambda p: ", ".join(p["fleets"]), undo=_undo)


def add_load(book: Book, sheet: str, *, fleet_size: float, kwh_per_vehicle_day: float | None, home_charging_share: float | None, home_shares: dict[str, float] | None,
             work_shares: dict[str, float] | None, step_hours: float, electric: Any, mode: str,
             home_profile: list[float] | None = None, work_profile: list[float] | None = None) -> dict[str, Any]:
    """Add the charging load of a fleet to the demand series ``sheet``. ``electric``: ``rows -> columns`` that are electricity."""
    names = [n for n in book.names(sheet) if n != "period"]
    profiles = {k: ev_movement.weights(v, 24, k) for k, v in (("home_profile", home_profile), ("work_profile", work_profile))}
    ev_movement.check_inputs(fleet_size, kwh_per_vehicle_day, home_charging_share, home_profile, work_profile)
    kwh_per_vehicle_day = kwh_per_vehicle_day or 0.0
    if fleet_size > 0:
        ev_movement.check_stamps(book.stamps(sheet))
    values = book.before(LOAD, sheet, "", names, mode)
    base = [{n: values[n][i] for n in names} for i in range(len(book.rows(sheet) or []))]
    home, work = ev_movement.charging_shares(base, names, home_shares, work_shares, electric(base))
    alpha = min(1.0, max(0.0, home_charging_share or 0.0))
    default = ev_movement.charging_shares(base, names, None, None, electric(base))[0]
    parameters = {
        "fleet_size": fleet_size, "kwh_per_vehicle_day": kwh_per_vehicle_day, "home_charging_share": alpha, "step_hours": step_hours,
        "home_shares": {n: s for n, s in home.items() if s} if home_shares else None, "work_shares": {n: s for n, s in work.items() if s} if work_shares else None,
        **{k: list(v) for k, v in profiles.items() if v},
    }
    entry, _changed = book.apply(FUNCTION, LOAD, sheet, "", default, parameters=parameters, target="loads", source=SOURCE, mode=mode, **store.now())
    energy = ev_movement.charging_mw(book.stamps(sheet), fleet_size, kwh_per_vehicle_day, alpha, step_hours, *profiles.values())[2]
    return {
        "rows": len(base), "addedMwh": round(energy, 3), "homeMwh": round(energy * alpha, 3), "workMwh": round(energy * (1.0 - alpha), 3),
        "windowDays": round(len(base) * max(step_hours, 1e-9) / ev_movement.HOURS_PER_DAY, 4), "columns": len(names), "ids": [] if entry is None else [entry],
    }


def write_fleets(book: Book, config: dict[str, Any] | None) -> dict[str, Any]:
    """Write the fleets of ``config`` in place of those that are there."""
    out = fleet.compute_rows(book.model(), config)
    return {**out, "ids": book.own_rows(FUNCTION, FLEETS, out, {"fleets": [f["name"] for f in out["fleets"]]}, target="EV fleets", source=SOURCE, **store.now())}
