"""The one small model that the checks of the app go on from: one bus, one load, three generators, four snapshots of two hours.

The page of the model is ``docs/reference-model.md``.

A case is this model plus one change, made on a copy of the stored session (:func:`copy`); its expected value is an answer below plus a difference that can be
stated by hand. The numbers are chosen so that a factor cannot hide: no 1 and no 0 where something is multiplied, different things have different numbers, a
snapshot stands for two hours and the run for 8 / 8760 of a year.

Answers, by hand: the cheapest unit first at every snapshot.

======== ===== ===== ===== ===== ============ =====================
hour      0     2     4     6    MWh          t CO2 per MWh
======== ===== ===== ===== ===== ============ =====================
load      90    130   170   110  1000
coal      90    100   100   100  780          0.3 / 0.4  = 0.75
gas        0    30    60    10   200          0.2 / 0.5  = 0.4
oil        0     0    10     0   20           0.15 / 0.25 = 0.6
price     10    20    50    20
======== ===== ===== ===== ===== ============ =====================

cost = 780 * 10 + 200 * 20 + 20 * 50 = 12800
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.tests._function_check import Part

TIMES = tuple(f"2030-06-01 {hour:02d}:00:00" for hour in (0, 2, 4, 6))
WEIGHT = 2.0  # h of a snapshot
HOURS = WEIGHT * len(TIMES)
YEARS = HOURS / 8760
LOAD = (90.0, 130.0, 170.0, 110.0)  # MW
SIZE = {"coal": 100.0, "gas": 60.0, "oil": 40.0}  # MW
COST = {"coal": 10.0, "gas": 20.0, "oil": 50.0}  # currency per MWh
CO2 = {"coal": 0.3, "gas": 0.2, "oil": 0.15}  # t per MWh of fuel
EFFICIENCY = {"coal": 0.4, "gas": 0.5, "oil": 0.25}
OWNER = {"coal": "North", "gas": "South", "oil": "South"}

ENERGY = {"coal": 780.0, "gas": 200.0, "oil": 20.0}  # MWh in the run
PRICE = (10.0, 20.0, 50.0, 20.0)  # currency per MWh
TOTAL = 12800.0  # currency in the run
TONNES = {name: ENERGY[name] * CO2[name] / EFFICIENCY[name] for name in ENERGY}  # 585, 80 and 12 t

SHEETS: dict[str, list[dict[str, Any]]] = {
    "snapshots": [{"snapshot": t, "objective": WEIGHT, "stores": WEIGHT, "generators": WEIGHT} for t in TIMES],
    "buses": [{"name": "grid", "carrier": "AC", "v_nom": 380, "x": 127, "y": 37}],
    "carriers": [{"name": "AC"}, *({"name": name, "co2_emissions": CO2[name]} for name in CO2)],
    "generators": [
        {"name": name, "bus": "grid", "carrier": name, "p_nom": SIZE[name], "marginal_cost": COST[name], "efficiency": EFFICIENCY[name], "owner": OWNER[name]} for name in SIZE
    ],
    "loads": [{"name": "town", "bus": "grid"}],
    "loads-p_set": [{"snapshot": t, "town": mw} for t, mw in zip(TIMES, LOAD, strict=True)],
}


def dispatch(offers: dict[str, tuple[float, float]], load: tuple[float, ...] = LOAD) -> tuple[dict[str, list[float]], float]:
    """``({unit: MW at each snapshot}, cost)`` of units ``{name: (MW, currency per MWh)}``, the cheapest first: the hand rule of every case."""
    out: dict[str, list[float]] = {name: [] for name in offers}
    cost = 0.0
    for need in load:
        for name, (size, price) in sorted(offers.items(), key=lambda kv: kv[1][1]):
            mw = min(need, size)
            need -= mw
            out[name].append(mw)
            cost += WEIGHT * mw * price
        assert need < 1e-9, "the hand rule needs units enough for the load"
    return out, cost


def units(**changed: tuple[float, float]) -> dict[str, tuple[float, float]]:
    """The generators of the base as offers, with some replaced or added."""
    return {name: (SIZE[name], COST[name]) for name in SIZE} | changed


def load_once(part: Part, session: str = "base") -> str:
    """Puts the model in the server: the one upload. The person of this project has the experimental functions on, so that a run may use them."""
    from backend.app.project_settings import app_state
    from backend.app.session import model_store

    part.api("POST", "/api/session/model", {"model": SHEETS, "sessionId": session, "filename": "base.xlsx"})
    model_store.set_app_state(session, {app_state.SETTINGS_KEY: json.dumps({"showExperimental": True})})
    return session


def copy(part: Part, source: str, label: str) -> str:
    """A new session with the stored project of ``source`` and its journal. Nothing is loaded or uploaded again."""
    target = part.new_session(label)
    while (part.folder / "data" / "session" / target).is_dir():  # a part that goes on from the folder of another one counts from the start
        target = part.new_session(label)
    for folder in (part.folder / "data" / "session", part.folder / "journal"):
        if (folder / source).is_dir():
            shutil.copytree(folder / source, folder / target)
    name_it(part.folder / "data" / "session" / target / "project.db", target)
    part.counts["copies of a stored model"] += 1
    return target


def name_it(project: Path, session: str) -> None:
    """The stored project names its session: the copy gets its own name."""
    with closing(sqlite3.connect(project)) as db, db:
        db.execute("UPDATE _project SET v = ? WHERE k = 'sessionId'", (f'"{session}"',))


def changed(sheet: str, name: str, /, **values: Any) -> dict[str, list[dict[str, Any]]]:
    """The sheets of the base with one thing changed: the row ``name`` of ``sheet`` with ``values``, added when there is none. The base stays as it is."""
    out = deepcopy(SHEETS)
    rows = out.setdefault(sheet, [])
    row = next((r for r in rows if r.get("name") == name), None)
    if row is None:
        rows.append({"name": name, **values})
    else:
        row.update(values)
    return out
