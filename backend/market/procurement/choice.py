r"""Exactly one tariff of a group: the site is solved once with each, and the cheapest is kept. Also the reference of a site with gas.

Algorithm:
    $$ T^* = \arg\min_T \Big( \min_{x, q, i, \dots} C(x, q, i, \dots \mid T) + n F_T \Big) $$
    ASCII: T* = the tariff with the least (cost of the best plan under T + n * fixed part of T)

    Each tariff gets the plan that is best under it: a battery runs and is sized differently under a demand charge than under a price by hour, so a bill of the same
    use under another tariff would not be a basis for a decision. One solve for each tariff also keeps the prices by hour, which a binary would take away.

    A site with tariffs to choose for power and for gas is solved with each pair, for a heat pump or a CHP ties the two together; a tariff is then shown with the best other one.

    The reference of a site with gas: the same site with the equipment that stands today, under the tariffs of the plan and with the same offers, and without targets that
    must be met. It is solved once more, only when the run may choose the size of own equipment, and shows what the plan changes: gas, power and both bills.

    Several years: the site is under one tariff for the whole run, whose lines may change from year to year, and the costs are present values.

    Several sites: each choice is compared with the other sites on their first tariff, and then the best of each are solved together. That is exact while no limit
    ties the sites to each other.
"""
from __future__ import annotations

import logging
from itertools import product
from typing import Any

from backend.app.hook_registry.table import use

from . import bill
from .solve import Key, ProcurementRun
from .tables import ENERGIES, FIXED_PART
from .tariff import TariffRun

solve_progress = use("progress.solve_progress")
_log = logging.getLogger(__name__)


def _offline(run: ProcurementRun, tariff: TariffRun) -> float:
    """The fixed part with its levies, which is no part of the problem [currency, present value]."""
    return run.present(lambda y: sum(row["cost"] * tariff.in_year(y).factor(x) for row in run.tariff_bill(tariff, y) for x in tariff.in_year(y).lines if x.name == row["line"] and x.part == FIXED_PART))


def compares_today(run: ProcurementRun) -> bool:
    """Whether the plan is compared with the equipment of today: a site with gas, and own equipment whose size is chosen."""
    return any(s.site.gas_bus and run.chosen_sizes(s) for s in run.sites)


def solve(run: ProcurementRun, solve_kwargs: dict[str, Any]) -> tuple[str, str, str]:
    """Solve the run with the best tariffs of each site. ``(status, condition, note)``, as the engine asks for."""
    first = dict(run.chosen)
    pairs = {s.site.name: [dict(zip(keys, found, strict=True)) for found in product(*(s.sold(e) for _, e in keys))]
             for s in run.sites if (keys := [(s.site.name, e) for e in ENERGIES if s.sold(e)])}
    open_sites = [s for s in run.sites if len(pairs.get(s.site.name, [])) > 1]
    today = compares_today(run)
    solve_progress.set_solve_count(sum(len(pairs[s.site.name]) - 1 for s in open_sites) + 2 + today)
    solved: dict[Key, TariffRun] | None = None
    answer = ("warning", "unknown")

    def once(chosen: dict[Key, TariffRun]) -> bool:
        nonlocal solved, answer
        run.chosen = solved = dict(chosen)
        status, condition = run.n.optimize(**solve_kwargs)
        answer = (str(status), str(condition))
        _log.info("procurement: tariffs %s - status=%s condition=%s", {k: t.name for k, t in chosen.items()}, status, condition)
        return answer[0] == "ok"

    best = dict(first)
    good = once(first) if open_sites or not today else False
    first_answer = (good, float(run.n.objective) if good else 0.0, {t.name: run.drawn(t) for t in first.values()} if good else {}, answer[1])
    for site in open_sites:
        found: list[tuple[float, dict[Key, TariffRun]]] = []
        seen = run.compared.setdefault(site.site.name, {})
        for pair in pairs[site.site.name]:
            chosen = {**first, **pair}
            if chosen == first:
                ok, objective, drawn, condition = first_answer
            else:
                ok = once(chosen)
                objective, drawn, condition = (float(run.n.objective) if ok else 0.0), ({t.name: run.drawn(t) for t in pair.values()} if ok else {}), answer[1]
            cost = objective + sum(_offline(run, t) for t in chosen.values()) if ok else None
            if cost is not None:
                found.append((cost, pair))
            for tariff in pair.values():
                old = seen.get(tariff.name)
                if old is None or (cost is not None and (old["cost"] is None or cost < old["cost"])):
                    seen[tariff.name] = {"cost": cost, "drawn": drawn.get(tariff.name), "condition": condition}
        if found:
            best |= min(found, key=lambda x: x[0])[1]
    notes = []
    if today:
        run.as_today = True
        if once(best):
            run.collect()
            run.today = {s.site.name: bill.summary(run, s) for s in run.sites if s.site.gas_bus and run.chosen_sizes(s)}
        else:
            run.today = {s.site.name: {"reason": f"The site has no plan with the equipment that stands today: the solver said {answer[1]}."} for s in run.sites if s.site.gas_bus}
        run.as_today = False
        notes.append("Procurement: the site was also solved with the equipment that stands today, to show what the plan changes.")
    if today or best != solved:
        once(best)
    if open_sites:
        said = "; ".join(f"{s.site.name}: {', '.join(t.name for t in run.in_force(s))} of {', '.join(t.name for t in s.tariffs)}" for s in open_sites)
        notes.insert(0, f"Procurement: the site was solved once with each tariff, and the cheapest is kept ({said}).")
    return *answer, " ".join(notes)
