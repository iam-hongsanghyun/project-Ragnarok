r"""LT, MT and ST of one chain side by side: cost, shed load, emissions, price, how far ST left its plans, and what to look at.

Everything is read from the two stored runs. The gap compares a coarse solve with a fine one:

$$ g = 100\,\frac{C_{ST} - C_{MT}}{\lvert C_{MT} \rvert} $$
ASCII: gap = 100 * (C_ST - C_MT) / |C_MT|

:math:`C`: cost of the run window (currency), load shedding and the penalty of missing reserve included. MT has long time steps and may leave out unit commitment,
so it is usually the cheaper one; the gap holds that and the loss from the windows, and is not the distance of ST to the optimum.

With LT in the chain there is such a distance. LT's problem is the full one with fewer rules and averaged hours, so its cost is not above
the best possible cost :math:`C^*` (docs/optimisation-chain.md §2.3), and the chain cannot be further from it than

$$ d = 100\,\frac{I_{LT} + C_{ST} - C_{LT}}{\lvert C_{LT} \rvert} $$
ASCII: d = 100 * (I_LT + C_ST - C_LT) / |C_LT|

With a reliability target, LT also holds the firm capacity PASA asked for and the maintenance dates of the pass before. The best possible cost is then
that of the problem with the same requirement and dates.

With outage samples, :math:`C_{ST}` is the mean over them. LT has the average loss, so the bound then holds for the expected cost, which that mean estimates.

:math:`I_{LT}`: investment and fixed cost of the assets LT sized, part of :math:`C_{LT}` and not of :math:`C_{ST}` (currency, run window).

In a pathway every investment period has its own MT and ST run, and :math:`C_{LT}` is the weighted cost of all of them. The distance is then that of the
weighted total :math:`\sum_p \omega_p (I_p + C_{ST,p})` (:mod:`backend.run.engine.plan_periods`); one year alone has none.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.run.engine import plan_paths as paths
from backend.structure.stages.chain import (
    water_cuts,
    water_values,
)

from . import definition as chain_definition
from . import figures, mt_update, pathway, runner, stages

periods = use("engine.plan_periods")
mh = use("hook_registry.module_hooks")
run_currency = use("utils.currency")
run_store = use("history.run_store")
total_cost = use("results_engine.total_cost")
reserve_hint = None
with mh.part_may_be_absent():
    reserve_hint = use("reserves.infeasible_hint")


def _link(meta: dict[str, Any]) -> dict[str, Any] | None:
    """``{id, stage, mtRun, about}`` (and ``period`` in a pathway) of a run of a chain. Runs stored before the tag existed state the name of their MT run only."""
    if isinstance(meta.get("chain"), dict):
        return meta["chain"]
    if runner.TAG not in (meta.get("tags") or []):
        return None
    chain = ((run_store.get_run_analytics(str(meta["name"])) or {}).get("options") or {}).get(runner.OPTION_KEY) or {}
    return {"id": chain.get("mtRun"), "stage": "st", "mtRun": chain.get("mtRun"), "about": ""} if chain.get("mtRun") else None


def _mt_of(link: dict[str, Any], metas: list[dict[str, Any]], stage: str = "mt") -> str | None:
    """The MT (or ``lt``) run by the chain's id, so a renamed run is found; else MT by name. ``None`` when it was deleted."""
    year = link.get("period") if stage == "mt" else None  # one LT run serves every period
    tagged = (m for m in metas if (m.get("chain") or {}).get("stage") == stage and m["chain"].get("id") == link["id"] and m["chain"].get("period") == year)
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
                "period": link.get("period"),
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
    return _mt_of({"id": chain.get("id"), "mtRun": chain.get("mtRun"), "period": (chain.get("period") or {}).get("period")}, run_store.list_runs())


def _year(run: str, bundle: dict[str, Any], chain: dict[str, Any]) -> dict[str, Any]:
    """One period of a pathway: cost and shed load of its ST run (the mean over outage samples), cost of its MT run, and what the year costs."""
    st, drawn = figures.of_result(bundle.get("result") or {}), _outages(chain)
    spread = (drawn or {}).get("spread")
    failed = bool(figures.failed_window(bundle.get("result") or {})) or bool(drawn and drawn["failed"])
    mt_name = mt_run(chain)
    mt_bundle = run_store.get_run_analytics(mt_name) if mt_name else None
    mt_cost = figures.of_result(mt_bundle.get("result") or {})["cost"] if mt_bundle else None
    keys = ("cost", "shedMwh", "emissionsTco2", "reserveShortMwh")
    cost, shed, emitted, missing = (spread[k] and spread[k]["mean"] for k in keys) if spread else (st[k] for k in keys)
    return {
        "run": run, "mtRun": mt_name, "cost": None if failed else cost, "shedMwh": None if failed else shed, "emissionsTco2": None if failed else emitted,
        "reserveShortMwh": None if failed else missing,
        "mtCost": mt_cost, "gapPercent": None if failed or mt_cost is None or cost is None else _percent(cost - mt_cost, mt_cost),
    }


def _periods(run: str, bundle: dict[str, Any], chain: dict[str, Any]) -> dict[str, Any] | None:
    """Every period of the pathway ``run`` belongs to, and their weighted total. Its own period is ``run``; the others are their newest ST runs."""
    if not chain.get("period"):
        return None
    newest: dict[int, str] = {}
    for meta in run_store.list_runs():  # newest first
        link = meta.get("chain") or {}
        if link.get("stage") == "st" and link.get("id") == chain["id"]:
            newest.setdefault(link.get("period"), str(meta["name"]))
    newest[chain["period"]["period"]] = run
    rows = []
    empty = dict.fromkeys(("run", "mtRun", "cost", "shedMwh", "emissionsTco2", "reserveShortMwh", "mtCost", "gapPercent"))
    for p in chain["periods"]:
        name = newest.get(p["period"])
        seen = empty if name is None else _year(name, *((bundle, chain) if name == run else _bundle(name)))
        rows.append({
            **{k: p[k] for k in ("period", "weight", "years", "investment")}, **seen,
            "yearCost": None if seen["cost"] is None else p["investment"] + seen["cost"],
        })
    total = periods.weighted_total(rows)
    lt_name = _mt_of({"id": chain.get("id")}, run_store.list_runs(), "lt")
    lt_bundle = run_store.get_run_analytics(lt_name) if lt_name else None
    lt_cost = None
    if lt_bundle:
        lt_result = lt_bundle.get("result") or {}
        lt_cost = figures.of_result(lt_result)["cost"]
        if not total_cost(lt_result)[1] and not any(str(c.get("label")).startswith("Fixed O&M") for c in lt_result.get("costBreakdown") or []):  # a run stored before its cost table had the fixed cost per MW
            lt_cost = None if lt_cost is None else lt_cost + sum(p["weight"] * p["fixedCost"] for p in chain["periods"])
    return {
        "period": chain["period"]["period"], "rows": rows, "total": total, "ltCost": lt_cost, "limitsNote": None if chain.get("capacities") else pathway.BY_YEARS,
        "atMostPercent": None if total is None or lt_cost is None else _percent(total - lt_cost, lt_cost),
    }


def _no_solution(drawn: dict[str, Any], shedding: bool) -> str:
    """What to do about outage samples without a solution. ``shedding``: the run could shed load, so capacity is not what it lacked."""
    return (
        f"ST has no solution in outage sample {', '.join(map(str, drawn['failed']))} ({len(drawn['failed'])} of the {len(drawn['samples'])} solved), "
        "so there is no mean and no range. "
        + ("Load shedding is on, so missing capacity is not the cause. Look for a limit that cannot be kept while units are out, such as a yearly limit, "
           "a minimum output or a ramp limit." if shedding else
           "Switch load shedding on: a sample then shows what is missing, and its cost.")
    )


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
    cost, shed = (spread["cost"] and spread["cost"]["mean"], spread["shedMwh"]["mean"]) if spread else (st["cost"], st["shedMwh"])
    gap = _percent(cost - mt["cost"], mt["cost"]) if mt and not failed and None not in (cost, mt["cost"]) else None
    sized = _sized(chain, None if failed else cost)
    hint = reserve_hint((bundle.get("options") or {}).get("reserveConfig")) if reserve_hint is not None else None
    warnings = []
    if drawn and drawn["failed"]:
        warnings.append(_no_solution(drawn, bool((bundle.get("options") or {}).get("enableLoadShedding"))) + (f" {hint}" if hint else ""))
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
            + (f" {hint}" if hint else "")
        )
    if sized and (shed or (mt or {}).get("shedMwh")):
        warnings.append(
            "Load is shed on the capacities LT chose. LT does not see peaks shorter than its time step, rolling windows, or maintenance without dates. "
            "Use a shorter time step of the LT run, or give maintenance its dates before the run."
        )
    missing = {"LT": (sized or {}).get("reserveShortMwh"), "MT": (mt or {}).get("reserveShortMwh"),
               "ST": spread["reserveShortMwh"] and spread["reserveShortMwh"]["mean"] if spread else st["reserveShortMwh"]}
    if any(missing.values()):
        warnings.append("Operating reserve is missing, at the shortfall price: "
                        + ", ".join(f"{stage} {mwh:,.6g} MWh" for stage, mwh in missing.items() if mwh is not None) + ".")
    years = _periods(run, bundle, chain)
    lacking = [str(y["period"]) for y in (years or {}).get("rows") or [] if y["yearCost"] is None and y["run"] != run]
    if lacking:
        warnings.append(f"Period {', '.join(lacking)} has no complete ST run in History, so there is no total over the periods.")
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
    values = _water(mt_bundle)
    if values:
        link = next((x for x in chain_definition.plan_links(chain["definition"]) if x["quantity"] == paths.STORAGE), None)
        used = (options.get("chainSettings") or {}).get("method") or paths.Settings.method
        made_with = paths.CUTS if values.get("sddp") else used
        values["method"] = None if link is None else link.get("method") or made_with
    stage = ((mt_bundle or {}).get("options") or {}).get(stages.OPTION_KEY) or {}
    return {
        "run": run, "chain": chain.get("id") or chain.get("mtRun"), "about": chain.get("about") or "", "definition": chain["definition"],
        "currency": run_currency.of_run(options), "st": st,
        "mt": None if mt is None else {"run": mt_name, **mt, "stepHours": stage.get("stepHours"), "commitment": stage.get("commitment")},
        "gapPercent": gap, "plans": follow, "lt": sized, "periods": years, "maintenance": chain.get("maintenance"), "adequacy": chain.get("adequacy"), "outages": drawn,
        "updates": (bundle.get("result") or {}).get(mt_update.UPDATES_KEY), "water": values, "warnings": warnings, "canRerun": mt is not None,
        "thresholds": {"gapWarnPct": settings.gap_warn_pct, "planWarnPct": settings.plan_warn_pct},
    }


def water(run: str, *, points: bool = False, storage: str | None = None) -> dict[str, Any]:
    """The values of water of an MT run that solved inflow scenarios, or of the MT run of an ST run.

    Args:
        run: name of the run.
        points: every point in time instead of the mean over them.
        storage: only this one.
    """
    bundle = run_store.get_run_analytics(run)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"No run named {run!r}.")
    chain = (bundle.get("options") or {}).get(runner.OPTION_KEY)
    if isinstance(chain, dict) and chain.get("definition"):
        name = mt_run(chain)
        bundle = run_store.get_run_analytics(name) if name else None
        if name is None or bundle is None:
            raise HTTPException(status_code=404, detail="The MT run of this chain is no longer in History.")
        run = name
    found = _water(bundle, points=points)
    if found is None:
        raise HTTPException(status_code=400, detail=f"Run {run!r} solved no inflow scenarios. Switch the chain setting inflowScenarios on and run MT.")
    if storage is not None:
        found["storages"] = [s for s in found["storages"] if s["name"] == storage]
        if not found["storages"]:
            raise HTTPException(status_code=404, detail=f"Run {run!r} has no value of water for {storage!r}.")
        if found.get("sddp"):
            found["sddp"]["storages"] = [s for s in found["sddp"]["storages"] if s["name"] == storage]
    return {"run": run, "currency": run_currency.of_run(bundle.get("options")), **found}


def _water(mt_bundle: dict[str, Any] | None, *, points: bool = False) -> dict[str, Any] | None:
    """``{scenarios, storages, sddp}`` of an MT run; ``None`` when it solved no inflow scenarios. A scenario with the inflow of the model has the figures of the run.
    ``scenarios`` and ``storages`` are what each scenario says when it knows its whole future, ``sddp`` (or ``None``) what water is worth when the next inflow is not known."""
    result = (mt_bundle or {}).get("result") or {}
    found = (result.get(stages.PAYLOAD_KEY) or {}).get("water")
    if not found:
        return None
    scenarios = [s if "cost" in s else {**s, **figures.of_result(result)} for s in found["scenarios"]]
    made = result[stages.PAYLOAD_KEY]
    return {"scenarios": scenarios, "storages": found["storages"] if points else [water_values.means(s) for s in found["storages"]], "sddp": _sddp(made, points=points)}


#: Lines of a storage in the report of SDDP, one number per point in time.
_LINES = ("value", "valueLow", "valueHigh", "level", "levelLow", "levelP10", "levelP90", "levelHigh")


def _sddp(made: dict[str, Any], *, points: bool) -> dict[str, Any] | None:
    """The report of SDDP; with ``points`` also each line over time and the future cost of each storage as a function of its level. Without: means over time."""
    report = made.get("sddp")
    if not report:
        return None
    if not points:
        return {**report, "storages": [
            {**{k: v for k, v in s.items() if k not in (*_LINES, "times")}, **{k: water_values.over_time(s["times"], s[k], level=k.startswith("level")) for k in _LINES}}
            for s in report["storages"]
        ]}
    cuts = water_cuts.read({water_cuts.SHEET: made.get("cuts") or []})
    curves: dict[str, list[dict[str, Any]]] = {}
    if cuts is not None:
        lines = {s["name"]: ([pd.Timestamp(t).value for t in s["times"]], s["level"]) for s in report["storages"]}
        size = {s["name"]: s["capacity"] for s in report["storages"]}
        for border in cuts.borders:
            levels = np.array([np.interp(border.time, *lines[name]) for name in cuts.names])
            for i, name in enumerate(cuts.names):
                curves.setdefault(name, []).append({"time": pd.Timestamp(border.time).isoformat(), "points": water_cuts.curve(border, i, levels, size[name])})
    return {**report, "storages": [{**s, "curves": curves.get(s["name"], [])} for s in report["storages"]]}


def _missed(adequacy: dict[str, Any] | None) -> list[str]:
    """Why the reliability target is not met, when it is not."""
    if not adequacy or adequacy["met"]:
        return []
    years = adequacy.get("periods")
    short = None if years else adequacy["passes"][adequacy["used"] - 1]["shortfallMw"]
    eue = adequacy.get("measure") == "eue"
    key, name, unit = ("eue", "EUE", "MWh/yr") if eue else ("lole", "LOLE", "h/yr")
    why = {
        "tolerance": "That is below the tolerance (toleranceMw, tolerancePct), so the loop ended.",
        "fixed": f"No asset{' that exists there' if years else ''} is extendable, so LT could not build more.",
        "rounds": f"LT was solved again {len(adequacy['passes']) - 1} time(s), the most that maxRounds allows; the pass with the lowest {name} {'in its worst period ' if years else ''}was used.",
    }[adequacy["status"]]
    if years:
        lacking = "; ".join(f"{y['period']}: {name} {y[key]:g} {unit}, {y['shortfallMw']:,.6g} MW of firm capacity missing" for y in years if not y["met"])
        return [f"The reliability target of {adequacy['target']:g} {unit} is not met in every period. {lacking}. {why}"]
    return [f"The reliability target is not met: {name} is {adequacy[key]:g} {unit}, the target {adequacy['target']:g} {unit}, and {short:,.6g} MW of firm capacity are missing. {why}"]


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
    ``st_cost`` is ``None`` when ST did not finish. In a pathway, ``investment`` and ``chainCost`` are those of this year; the run and its figures are
    those of LT over all periods, so there is no ``atMostPercent`` here."""
    chosen = chain.get("capacities")
    if not chosen:
        return None
    name = _mt_of({"id": chain.get("id")}, run_store.list_runs(), "lt")
    bundle = run_store.get_run_analytics(name) if name else None
    stage = ((bundle or {}).get("options") or {}).get(stages.OPTION_KEY) or {}
    missing = (chain.get("capacityMarket") or {}).get("shortfallCostRun") or 0.0  # LT paid it for capacity that is not there; ST does not see it
    total = None if st_cost is None else st_cost + chosen["investment"] + missing
    lt = figures.of_result(bundle.get("result") or {}) if bundle else {}
    return {
        "run": name, **lt, "stepHours": stage.get("stepHours"), "commitment": stage.get("commitment"), "capacities": chosen["rows"],
        "investment": chosen["investment"], "chainCost": total, "atMostPercent": _percent(total - lt["cost"], lt["cost"]) if lt and lt["cost"] is not None and total is not None and not chain.get("period") else None,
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
    model, options = runner.st_only(stored["model"], stored.get("options") or {}, name, plan["rows"], definition, settings, plan.get("cuts"))
    return {"model": model, "scenario": stored.get("scenario") or {}, "options": options}
