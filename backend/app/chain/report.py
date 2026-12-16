r"""LT, MT and ST of one chain side by side: cost, shed load, emissions, price, how far ST left its plans, and what to look at.

Everything is read from the two stored runs. The gap compares a coarse solve with a fine one:

$$ g = 100\,\frac{C_{ST} - C_{MT}}{\lvert C_{MT} \rvert} $$
ASCII: gap = 100 * (C_ST - C_MT) / |C_MT|

:math:`C`: cost of the run window (currency), load shedding included. MT has long time steps and may leave out unit commitment,
so it is usually the cheaper one; the gap holds that and the loss from the windows, and is not the distance of ST to the optimum.

With LT in the chain there is such a distance. LT's problem is the full one with fewer rules and averaged hours, so its cost is not above
the best possible cost :math:`C^*` (docs/optimisation-chain.md §2.3), and the chain cannot be further from it than

$$ d = 100\,\frac{I_{LT} + C_{ST} - C_{LT}}{\lvert C_{LT} \rvert} $$
ASCII: d = 100 * (I_LT + C_ST - C_LT) / |C_LT|

With a reliability target, LT also holds the firm capacity PASA asked for and the maintenance dates of the pass before. The best possible cost is then
that of the problem with the same requirement and dates.

With outage samples, :math:`C_{ST}` is the mean over them. LT has the average loss, so the bound then holds for the expected cost, which that mean estimates.

:math:`I_{LT}`: investment and fixed cost of the assets LT sized, part of :math:`C_{LT}` and not of :math:`C_{ST}` (currency, run window).
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app import run_store
from backend.pypsa.chain import paths

from . import figures, runner, stages


def _link(meta: dict[str, Any]) -> dict[str, Any] | None:
    """``{id, stage, mtRun, about}`` of a run of a chain. Runs stored before the tag existed state the name of their MT run only."""
    if isinstance(meta.get("chain"), dict):
        return meta["chain"]
    if runner.TAG not in (meta.get("tags") or []):
        return None
    chain = ((run_store.get_run_analytics(str(meta["name"])) or {}).get("options") or {}).get(runner.OPTION_KEY) or {}
    return {"id": chain.get("mtRun"), "stage": "st", "mtRun": chain.get("mtRun"), "about": ""} if chain.get("mtRun") else None


def _mt_of(link: dict[str, Any], metas: list[dict[str, Any]], stage: str = "mt") -> str | None:
    """The MT (or ``lt``) run by the chain's id, so a renamed run is found; else MT by name. ``None`` when it was deleted."""
    tagged = (m for m in metas if (m.get("chain") or {}).get("stage") == stage and m["chain"].get("id") == link["id"])
    if stage != "mt":
        return next((str(m["name"]) for m in tagged), None)
    named = (m for m in metas if m.get("chainStage") and m["name"] == link.get("mtRun"))
    found = next(tagged, None) or next(named, None)
    return None if found is None else str(found["name"])


def listed() -> list[dict[str, Any]]:
    """Every ST run of a chain, newest first. ST runs with the same ``chain`` follow the plans of the same MT run."""
    metas = run_store.list_runs()
    out = []
    for meta in metas:
        link = _link(meta)
        if link and link["stage"] == "st":
            out.append({
                "run": meta["name"], "label": meta.get("label"), "savedAt": meta.get("savedAt"), "durationSeconds": meta.get("durationSeconds"),
                "chain": link["id"], "mtRun": _mt_of(link, metas), "about": link.get("about") or "",
            })
    return out


def _percent(value: float, base: float) -> float | None:
    return 100.0 * value / abs(base) if base else None


def _bundle(run: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(bundle, chainRun option)`` of a stored ST run."""
    bundle = run_store.get_run_analytics(run)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"No run named {run!r}.")
    chain = (bundle.get("options") or {}).get(runner.OPTION_KEY)
    if not isinstance(chain, dict) or not chain.get("definition"):
        raise HTTPException(status_code=400, detail=f"Run {run!r} is not the ST run of a chain. Choose one that Run chain made.")
    return bundle, chain


def mt_run(chain: dict[str, Any]) -> str | None:
    return _mt_of({"id": chain.get("id"), "mtRun": chain.get("mtRun")}, run_store.list_runs())


def compare(run: str, settings: paths.Settings) -> dict[str, Any]:
    """MT and ST of the chain that ``run`` (its ST run) belongs to, with the deviations from the plans and the warnings."""
    bundle, chain = _bundle(run)
    mt_name = mt_run(chain)
    mt_bundle = run_store.get_run_analytics(mt_name) if mt_name else None
    st, mt = figures.of_result(bundle.get("result") or {}), figures.of_result(mt_bundle.get("result") or {}) if mt_bundle else None
    follow = [
        {**d, "percent": _percent(max(d["above"], d["below"]), d["largest"])} for d in (bundle.get("result") or {}).get(paths.FOLLOW_KEY) or []
    ]
    stopped = figures.failed_window(bundle.get("result") or {})
    drawn = _outages(chain)
    spread = (drawn or {}).get("spread")
    failed = bool(stopped) or bool(drawn and drawn["failed"])
    # With outage samples, what ST costs and sheds is the mean over them.
    cost, shed = (spread["cost"]["mean"], spread["shedMwh"]["mean"]) if spread else (st["cost"], st["shedMwh"])
    gap = _percent(cost - mt["cost"], mt["cost"]) if mt and not failed else None
    sized = _sized(chain, None if failed else cost)
    warnings = []
    if drawn and drawn["failed"]:
        warnings.append(
            f"ST has no solution in outage sample {', '.join(map(str, drawn['failed']))} of {len(drawn['samples'])}, so there is no mean and no range. "
            "Switch load shedding on: a sample then shows what is missing, and its cost."
        )
    large = {u["name"]: u for found in (drawn, chain.get("adequacy")) for u in (found or {}).get("large") or []}
    for u in large.values():
        warnings.append(
            f"{u['name']} fails as one unit of {u['mw']:,.6g} MW, {u['percent']:.3g} % of peak load. If it stands for several units, give the size of "
            "one in the column outage_unit_mw."
            + ("" if (chain.get("adequacy") or {}).get("met", True) else " Until then, building more of it cannot bring LOLE below its own outages.")
        )
    if stopped:
        warnings.append(
            f"ST has no solution in window {stopped[0]} of {stopped[1]} and stopped there, so its figures cover only the windows before it and are not compared. "
            + ("LT chose the capacities and does not see peaks shorter than its time step, rolling windows, or maintenance without dates: use a "
               "shorter time step of the LT run. " if sized else "")
            + "Load shedding shows how much is missing."
        )
    if sized and (shed or (mt or {}).get("shedMwh")):
        warnings.append(
            "Load is shed on the capacities LT chose. LT does not see peaks shorter than its time step, rolling windows, or maintenance without dates. "
            "Use a shorter time step of the LT run, or give maintenance its dates before the run."
        )
    warnings += _missed(chain.get("adequacy"))
    if mt is None:
        warnings.append("The MT run of this chain is no longer in History, so there is nothing to compare with.")
    elif not failed and shed > mt["shedMwh"] + figures.NOISE * shed:
        warnings.append(
            f"ST sheds {shed:,.6g} MWh of load{' on average' if spread else ''}, MT {mt['shedMwh']:,.6g} MWh. "
            + ("MT has the average outage loss and does not see units fail together. " if spread else "The windows ran short where the plan did not expect it. ")
            + "A wider band, the method hard, or a longer look-ahead keeps more back."
        )
    if gap is not None and abs(gap) > settings.gap_warn_pct:
        warnings.append(f"ST costs {abs(gap):.3g} % {'more' if gap > 0 else 'less'} than MT, above the {settings.gap_warn_pct:g} % set for this warning.")
    warnings += [
        f"{d['name']}: ST left the plan by up to {max(d['above'], d['below']):,.6g} {d['unit']} ({d['percent']:.3g} % of its largest value), "
        f"above the {settings.plan_warn_pct:g} % set for this warning."
        for d in follow if d["percent"] is not None and d["percent"] > settings.plan_warn_pct
    ]
    options = bundle.get("options") or {}
    stage = ((mt_bundle or {}).get("options") or {}).get(stages.OPTION_KEY) or {}
    return {
        "run": run, "chain": chain.get("id") or chain.get("mtRun"), "about": chain.get("about") or "", "definition": chain["definition"],
        "currency": options.get("currencySymbol") or "", "st": st,
        "mt": None if mt is None else {"run": mt_name, **mt, "stepHours": stage.get("stepHours"), "commitment": stage.get("commitment")},
        "gapPercent": gap, "plans": follow, "lt": sized, "maintenance": chain.get("maintenance"), "adequacy": chain.get("adequacy"), "outages": drawn, "warnings": warnings, "canRerun": mt is not None,
        "thresholds": {"gapWarnPct": settings.gap_warn_pct, "planWarnPct": settings.plan_warn_pct},
    }


def _missed(adequacy: dict[str, Any] | None) -> list[str]:
    """Why the LOLE target is not met, when it is not."""
    if not adequacy or adequacy["met"]:
        return []
    short = adequacy["passes"][adequacy["used"] - 1]["shortfallMw"]
    why = {
        "tolerance": "That is below the tolerance (toleranceMw, tolerancePct), so the loop ended.",
        "fixed": "No asset is extendable, so LT could not build more.",
        "rounds": f"LT was solved again {len(adequacy['passes']) - 1} time(s), the most that maxRounds allows; the pass with the lowest LOLE was used.",
    }[adequacy["status"]]
    return [f"The reliability target is not met: LOLE is {adequacy['lole']:g} h/yr, the target {adequacy['target']:g} h/yr, and {short:,.6g} MW of firm capacity are missing. {why}"]


def _outages(chain: dict[str, Any]) -> dict[str, Any] | None:
    """The outage samples of this run with mean, standard error and range. ``spread`` is ``None`` when a sample has no solution:
    a mean over the rest would leave out the worst ones. ``None`` without outages."""
    drawn = chain.get("outages")
    if not drawn:
        return None
    seen = drawn.get("samples") or []
    failed = [s["sample"] for s in seen if s.get("failedWindow")]
    return {**drawn, "samples": seen, "failed": failed, "spread": figures.spread(seen) if seen and not failed else None}


def _sized(chain: dict[str, Any], st_cost: float | None) -> dict[str, Any] | None:
    """What LT chose and what the whole chain costs. The run and its figures are ``None`` when the LT run was deleted;
    ``st_cost`` is ``None`` when ST did not finish."""
    chosen = chain.get("capacities")
    if not chosen:
        return None
    name = _mt_of({"id": chain.get("id")}, run_store.list_runs(), "lt")
    bundle = run_store.get_run_analytics(name) if name else None
    stage = ((bundle or {}).get("options") or {}).get(stages.OPTION_KEY) or {}
    total = None if st_cost is None else st_cost + chosen["investment"]
    lt = figures.of_result(bundle.get("result") or {}) if bundle else {}
    return {
        "run": name, **lt, "stepHours": stage.get("stepHours"), "commitment": stage.get("commitment"), "capacities": chosen["rows"],
        "investment": chosen["investment"], "chainCost": total, "atMostPercent": _percent(total - lt["cost"], lt["cost"]) if lt and total is not None else None,
    }


def st_again(run: str, definition: dict[str, Any] | None, settings: dict[str, Any]) -> dict[str, Any]:
    """Payload parts of a run that solves only ST again, on the plans of the same MT run.

    The model, scenario and other options are the stored ones, so a different result comes from ``definition`` and
    ``settings`` (over the run's own) alone.
    """
    _, chain = _bundle(run)
    name = mt_run(chain)
    plan = ((run_store.get_run_analytics(name) or {}).get("result") or {}).get(stages.PAYLOAD_KEY) if name else None
    if not plan:
        raise HTTPException(status_code=400, detail="The MT run of this chain is no longer in History. Run the chain again.")
    stored = run_store.get_run_model(run)
    if stored is None:
        raise HTTPException(status_code=404, detail=f"No run named {run!r}.")
    model, options = runner.st_only(stored["model"], stored.get("options") or {}, name, plan["rows"], definition, settings)
    return {"model": model, "scenario": stored.get("scenario") or {}, "options": options}
