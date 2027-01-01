"""The result of a site as one flat table, and several results side by side.

A case is a stored run: its label is the name the user gave it. Every figure is one the run has stored; the only thing worked out here is the difference from the first case.
"""
from __future__ import annotations

import math
from typing import Any

#: Parts of the table in their order: what the plan costs, what is signed, each line of the bill, own equipment, energy, peak, target, programs, CO2, risk.
COST, SIGNED, BILL, EQUIPMENT, ENERGY, PEAK, TARGET, PROGRAM, CO2, RISK = "total", "signed", "bill", "equipment", "energy", "peak", "target", "programs", "co2", "risk"
ORDER = (COST, SIGNED, BILL, EQUIPMENT, ENERGY, PEAK, TARGET, PROGRAM, CO2, RISK)
MONEY = "currency"
#: What counts as 0 in a case that does not have it. A share, a peak or CO2 that is not there is not known instead.
_NONE_IS_ZERO = (SIGNED, BILL, EQUIPMENT, PROGRAM)


def _row(part: str, item: str, unit: str, value: float | None, site: str = "", year: int | None = None) -> dict[str, Any]:
    return {"part": part, "site": site, "year": year, "item": item, "unit": unit, "value": value}


def table(block: dict[str, Any]) -> list[dict[str, Any]]:
    """The figures of a result block. Costs over several years are present values; a target and a program have a row for each year."""
    out = [_row(COST, "All sites", MONEY, block["total"])] if len(block["sites"]) > 1 else []
    for s in block["sites"]:
        def add(part: str, item: str, unit: str, value: float | None, year: int | None = None, site: str = s["site"]) -> None:
            out.append(_row(part, item, unit, value, site, year))

        add(COST, "Total cost", MONEY, s["total"])
        add(COST, "Bill", MONEY, s["billTotal"])
        add(COST, "Own equipment", MONEY, s["equipmentTotal"])
        if block.get("periods"):
            add(COST, "Total, not discounted", MONEY, s["undiscounted"])
        for o in s["offers"]:
            add(SIGNED, o["offer"], "MWh of certificates" if o["kind"] == "certificate" else "MW", o["certificatesMwh"] if o["kind"] == "certificate" else o["mw"])
        for b in s["bill"]:
            add(BILL, f"{'Sold surplus' if b['source'] == 'export' else b['name']}, {b['line']}", MONEY, b["cost"])
        for e in s["equipment"]:
            add(EQUIPMENT, e["name"], e["unit"], e["size"])
            add(EQUIPMENT, f"{e['name']}, cost", MONEY, e["cost"])
        add(ENERGY, "Power used", "MWh", s["demandMwh"])
        add(ENERGY, "Power bought", "MWh", s["boughtMwh"])
        if s.get("gasMwh"):
            add(ENERGY, "Gas bought", "MWh", s["gasMwh"])
        if s.get("unservedMwh"):
            add(ENERGY, "Not served", "MWh", s["unservedMwh"])
        if s.get("peakMw") is not None:
            add(PEAK, "Highest power through the meter", "MW", s["peakMw"])
        for t in s["targets"]:
            add(TARGET, t["target"], "share", t["reached"], t.get("year") if block.get("periods") else None)
        for p in s["programs"]:
            add(PROGRAM, p["program"], "MW", p["mw"], p.get("year") if block.get("periods") else None)
        if s.get("emissions") and s["emissions"]["tonnes"] is not None:
            add(CO2, "CO2 of what is bought and burned", "t", s["emissions"]["tonnes"])
    if risk := block.get("risk"):
        for name, m in [("Plan", risk["plan"]), *((mix_name(m), m) for m in risk["mixes"])]:
            out += [_row(RISK, f"{name}: {said}", MONEY, m[key]) for key, said in (("expected", "expected cost"), ("cvar", f"CVaR at {risk['cvarLevel']:g}"))]
    return sorted(out, key=lambda r: ORDER.index(r["part"]))


def mix_name(mix: dict[str, Any]) -> str:
    return f"Weight of risk {mix['weight']:g}" if mix["weight"] is not None else f"CVaR at most {mix['most']:g}"


def _change(value: float | None, first: float | None) -> float | None:
    """The change from the first case. A difference within the rounding of the solver is none."""
    if value is None or first is None:
        return None
    return 0.0 if math.isclose(value, first, rel_tol=1e-9, abs_tol=1e-9) else value - first


def compare(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Cases side by side.

    Args:
        cases: ``{"run", "label", "currency", "procurement"}`` of each, the first one is what the others are compared with. Runs with one label get the name of the run behind it.

    Returns:
        ``cases``, ``rows`` (``values`` and ``change`` from the first, one for each case; ``None`` = the case does not have it) and ``notes``.

    Raises:
        ValueError: a run has no site, or the currencies differ.
    """
    labels = [c["label"] for c in cases]
    cases = [{**c, "label": f"{c['label']} ({c['run']})" if labels.count(c["label"]) > 1 and c["label"] != c["run"] else c["label"]} for c in cases]
    if without := [c["label"] for c in cases if not c["procurement"]]:
        raise ValueError(f"No site was solved in {', '.join(without)}. Choose runs with a result of procurement.")
    if len(money := {c["currency"] for c in cases}) > 1:
        raise ValueError(f"The runs are in different currencies ({', '.join(sorted(money))}), and their costs cannot be compared.")
    tables = [{(r["part"], r["site"], r["year"], r["item"], r["unit"]): r["value"] for r in c["procurement"].get("table") or table(c["procurement"])} for c in cases]
    keys = sorted(dict.fromkeys(k for t in tables for k in t), key=lambda k: ORDER.index(k[0]))
    sites = [{s["site"] for s in c["procurement"]["sites"]} for c in cases]
    rows = []
    for key in keys:
        part, site, year, item, unit = key
        values = [t.get(key, 0.0 if part in _NONE_IS_ZERO and site in sites[i] else None) for i, t in enumerate(tables)]
        rows.append({"part": part, "site": site, "year": year, "item": item, "unit": unit, "values": values, "change": [_change(v, values[0]) for v in values]})
    notes = ["A contract, a line or equipment that a case does not have counts as 0 there."]
    for what, of in (("hours", lambda b: round(b["hours"], 3)), ("years", lambda b: [p["year"] for p in b.get("periods") or []])):
        if len({str(of(c["procurement"])) for c in cases}) > 1:
            said = "; ".join(f"{c['label']}: {of(c['procurement'])}" for c in cases)
            notes.append(f"The cases do not model the same {what} ({said}), so their costs are not for the same time.")
    return {"cases": [{"run": c["run"], "label": c["label"]} for c in cases], "currency": cases[0]["currency"], "rows": rows, "notes": notes}
