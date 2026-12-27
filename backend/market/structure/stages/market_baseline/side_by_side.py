"""Any stored runs side by side, such as one for each policy set: system measures, capacity by carrier, and WACC and prices of the projects."""

from __future__ import annotations

from typing import Any

from backend.app.exchange import Row
from backend.app.hook_registry.table import use

from .compare import MEASURES, figures, other_sheets, total
from .inputs import settings_of
from .results import Stored

ExchangeError = use("exchange.ExchangeError")
is_blank = use("exchange.is_blank")
GRID = use("project_finance.GRID")
History = use("project_finance.History")

#: Of each project and company in each year in which LT decided.
_PROJECT = ("needed_price", "expected_price", "wacc_after_tax")


def compare_runs(names: list[str]) -> dict[str, Any]:
    """Runs side by side over the years that all of them finished.

    Args:
        names: The stored runs, in the order in which they are shown; two or more.

    Returns:
        ``runs`` (title, policy set, stages; ``years`` and ``total`` with the system measures; ``capacity_mw`` by year and carrier), ``projects`` (one row
        for each year, project and company, with a value of each run or ``None``), ``years``, ``measures`` and ``notes``. The system measures need the
        days, so they are left out when a run did not run ST.
    """
    if len(names) < 2 or len(set(names)) < len(names):
        raise ExchangeError("side by side: name two or more different runs")
    runs = [Stored(n) for n in names]
    years = sorted(set.intersection(*(set(r.years()) for r in runs)))
    if not years:
        raise ExchangeError("side by side: the runs have no finished year in common")
    notes = [f"{r.name}: {', '.join(map(str, left))} left out, because another run has not finished them" for r in runs if (left := [y for y in r.years() if y not in years])]
    without = [r.name for r in runs if "ST" not in r.stages]
    if without:
        notes.append(f"ST did not run in {', '.join(without)}, so there is no cost, price or emission to compare; capacity and projects are compared")
    if len({r.stages for r in runs}) > 1:
        notes.append("The runs do not have the same stages, so part of a difference comes from that: " + "; ".join(f"{r.name} {', '.join(r.stages)}" for r in runs))
    out = []
    for name, run in zip(names, runs):
        by_year: dict[int, dict[str, Any]] = {}
        for y in years if not without else ():
            found, more = figures(run, y, settings_of(run.sheets))
            by_year[y] = {k: v for k, v in found.items() if k in MEASURES}
            notes += more
        out.append({"run": name, "title": run.name, "policy": run.policy, "stages": list(run.stages), "years": by_year, "total": total(by_year, None) if by_year else {},
                    "capacity_mw": {y: _capacity(run, y) for y in years}})
    notes += other_sheets({r["title"] if [o["title"] for o in out].count(r["title"]) == 1 else r["run"]: run.sheets for r, run in zip(out, runs)})
    return {"years": years, "runs": out, "projects": _projects(runs, years), "measures": {k: {"unit": u, "meaning": m} for k, (u, m) in MEASURES.items()},
            "notes": list(dict.fromkeys(notes))}


def _capacity(run: Stored, year: int) -> dict[str, float]:
    """MW in service at the end of a year, by carrier."""
    assets = run.assets(year)
    stores = {str(r["name"]): "" if is_blank(r.get("carrier")) else str(r["carrier"]) for sheet in ("storage_units", "stores") for r in run.sheets.get(sheet) or []}
    history, out = History(run.sheets | {"state_assets": assets}), {}
    for a in assets:
        if a["status"] == "running" and a["component"] not in GRID:
            carrier = stores.get(str(a["asset"])) if str(a["asset"]) in stores else history.place(a)[1]
            carrier = carrier or str(a["component"])
            out[carrier] = out.get(carrier, 0.0) + float(a["mw"])
    return dict(sorted(out.items()))


def _projects(runs: list[Stored], years: list[int]) -> list[Row]:
    rows: dict[tuple[int, str, str], Row] = {}
    for i, run in enumerate(runs):
        for r in run.table("project_finance"):
            if (year := int(r["time"])) not in years:
                continue
            key = (year, str(r["project"]), str(r["actor"]))
            row = rows.setdefault(key, {"year": key[0], "project": key[1], "actor": key[2]} | {k: [None] * len(runs) for k in _PROJECT})
            for k in _PROJECT:
                row[k][i] = r.get(k)
    return [rows[k] for k in sorted(rows)]
