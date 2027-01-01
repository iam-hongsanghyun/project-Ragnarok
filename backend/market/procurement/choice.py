r"""Exactly one tariff of a group: the site is solved once with each, and the cheapest is kept.

Algorithm:
    $$ T^* = \arg\min_T \Big( \min_{x, q, i, \dots} C(x, q, i, \dots \mid T) + n F_T \Big) $$
    ASCII: T* = the tariff with the least (cost of the best plan under T + n * fixed part of T)

    Each tariff gets the plan that is best under it: a battery runs and is sized differently under a demand charge than under a price by hour, so a bill of the same
    use under another tariff would not be a basis for a decision. One solve for each tariff also keeps the prices by hour, which a binary would take away.

    Several sites: each choice is compared with the other sites on their first tariff, and then the best of each are solved together. That is exact while no limit
    ties the sites to each other.
"""
from __future__ import annotations

import logging
from typing import Any

from backend.app.hook_registry.table import use

from .solve import TARIFF, ProcurementRun
from .tables import FIXED_PART
from .tariff import TariffRun

solve_progress = use("progress.solve_progress")
_log = logging.getLogger(__name__)


def _offline(run: ProcurementRun, tariff: TariffRun) -> float:
    """The fixed part with its levies, which is no part of the problem [currency]."""
    return sum(row["cost"] * tariff.factor(x) for row in run.tariff_bill(tariff) for x in tariff.lines if x.name == row["line"] and x.part == FIXED_PART)


def solve(run: ProcurementRun, solve_kwargs: dict[str, Any]) -> tuple[str, str, str]:
    """Solve the run with the best tariff of each site. ``(status, condition, note)``, as the engine asks for."""
    open_sites = [s for s in run.sites if len(s.tariffs) > 1]
    first = dict(run.chosen)
    solve_progress.set_solve_count(sum(len(s.tariffs) - 1 for s in open_sites) + 2)
    solved: dict[str, TariffRun] = {}
    answer = ("warning", "unknown")

    def once(chosen: dict[str, TariffRun]) -> bool:
        nonlocal solved, answer
        run.chosen = solved = dict(chosen)
        status, condition = run.n.optimize(**solve_kwargs)
        answer = (str(status), str(condition))
        _log.info("procurement: tariffs %s - status=%s condition=%s", {s: t.name for s, t in chosen.items()}, status, condition)
        return answer[0] == "ok"

    def keep(site: Any, tariff: TariffRun, good: bool) -> None:
        cost = float(run.n.objective) + sum(_offline(run, t) for t in solved.values()) if good else None
        run.compared.setdefault(site.site.name, {})[tariff.name] = {"cost": cost, "drawn": run.power(TARIFF + tariff.name) if good else None, "condition": answer[1]}

    good = once(first)
    for site in open_sites:
        keep(site, site.tariffs[0], good)
    for site in open_sites:
        for tariff in site.tariffs[1:]:
            keep(site, tariff, once({**first, site.site.name: tariff}))
    best = dict(first)
    for site in open_sites:
        costs = {t.name: c for t in site.tariffs if (c := run.compared[site.site.name][t.name]["cost"]) is not None}
        if costs:
            best[site.site.name] = next(t for t in site.tariffs if t.name == min(costs, key=costs.__getitem__))
    if best != solved:
        once(best)
    said = "; ".join(f"{s.site.name}: {run.chosen[s.site.name].name} of {', '.join(t.name for t in s.tariffs)}" for s in open_sites)
    return *answer, f"Procurement: the site was solved once with each tariff, and the cheapest is kept ({said})."
