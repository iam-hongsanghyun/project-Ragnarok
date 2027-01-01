"""Report sections of a run that solved the site of a buyer: inputs, plan, bill, cases side by side, risk and the limits that were stated.

Every figure is read from the block ``procurement`` of the stored run and from the rows that run was solved with; only the difference between two cases is worked out.
A run without a site has none of these sections but the plan, which says what to do.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.app.hook_registry.table import use

#: Sheets of the inputs and what the report calls them.
_INPUTS = (
    ("RAGNAROK_BuySites", "Sites"), ("RAGNAROK_BuyOffers", "Offers"), ("RAGNAROK_BuyTariffs", "Tariff lines"), ("RAGNAROK_BuyTargets", "Renewable targets"), ("RAGNAROK_BuyPrograms", "Programs"),
    ("RAGNAROK_BuyRisk", "Risk"), ("RAGNAROK_BuyScenarios", "Stated scenarios"),
)
_PARTS = {"total": "Cost", "signed": "Signed", "bill": "Bill", "equipment": "Own equipment", "energy": "Energy", "peak": "Peak", "target": "Renewable share", "programs": "Programs", "co2": "CO2", "risk": "Risk"}


def _columns(**labels: str) -> list[dict[str, str]]:
    return [{"key": k, "label": v} for k, v in labels.items()]


def _table(title: str, columns: list[dict[str, str]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "table", "title": title, "columns": columns, "rows": rows}


def _said(*paragraphs: str) -> dict[str, Any]:
    return {"type": "narrative", "paragraphs": [p for p in paragraphs if p]}


def _number(value: float | None) -> str | None:
    """Seven digits, as the result page shows them."""
    return None if value is None else f"{float(f'{value:.7g}'):,}".removesuffix(".0")


def _unit(unit: str, currency: str) -> str:
    return currency if unit == "currency" else unit


def _rows(block: dict[str, Any], currency: str, *parts: str) -> list[dict[str, Any]]:
    several = len(block["sites"]) > 1
    return [{"part": _PARTS[r["part"]], "item": f"{r['site']}: {r['item']}" if several and r["site"] else r["item"], "year": str(r["year"] or ""), "value": _number(r["value"]), "unit": _unit(r["unit"], currency)}
            for r in block.get("table") or [] if r["part"] in parts]


def _of(build: Callable[[dict[str, Any], dict[str, Any], str], list[dict[str, Any]]]) -> Callable[[dict[str, Any]], list[dict[str, Any]]]:
    def section(ctx: dict[str, Any]) -> list[dict[str, Any]]:
        block = ctx["result"].get("procurement")
        return build(ctx, block, ctx["currency"]) if block else []
    return section


def _inputs(ctx: dict[str, Any], block: dict[str, Any], currency: str) -> list[dict[str, Any]]:
    sheets = ctx["meta"].get("modelStatic") or {}
    out = []
    for sheet, title in _INPUTS:
        rows = [{k: f"{v:.10g}" if isinstance(v, float) else str(v) for k, v in r.items() if v not in (None, "")} for r in sheets.get(sheet) or []]
        rows = [r for r in rows if r]
        if rows:
            out.append(_table(title, [{"key": k, "label": k.replace("_", " ")} for k in dict.fromkeys(k for r in rows for k in r)], rows))
    return [*out, _said(f"Prices are in {currency} for each MWh, MW and month as the column says; a blank cell was not entered. Loads and own equipment are in the model of the run.")] if out else []


def _plan(ctx: dict[str, Any]) -> list[dict[str, Any]]:
    block, currency = ctx["result"].get("procurement"), ctx["currency"]
    if not block:
        return [{"type": "unavailable", "reason": "This run did not solve the site of a buyer.", "requires": "Enter a site in Market > Procurement and choose the site as what a run solves (procurementConfig)."}]
    columns = _columns(item="", **({"year": "Year"} if block.get("periods") else {}), value="Value", unit="Unit")
    return [
        _table("What is signed", columns, _rows(block, currency, "signed")), _table("Cost, energy and peak", columns, _rows(block, currency, "total", "energy", "peak", "target", "programs", "co2")),
        *([_table("Own equipment", columns, rows)] if (rows := _rows(block, currency, "equipment")) else []), _said(block["definition"]),
    ]


def _bill(ctx: dict[str, Any], block: dict[str, Any], currency: str) -> list[dict[str, Any]]:
    out = []
    for s in block["sites"]:
        rows = [{"name": "Sold surplus" if b["source"] == "export" else b["name"], "line": b["line"], "quantity": _number(b["quantity"]), "unit": b["unit"], "cost": _number(b["cost"])} for b in s["bill"]]
        rows.append({"name": "Sum", "line": "", "quantity": None, "unit": "", "cost": _number(s["billTotal"])})
        out.append(_table(f"Bill of {s['site']}", _columns(name="From", line="Line", quantity="Quantity", unit="Unit", cost=f"Cost ({currency})"), rows))
    return out


def _cases(ctx: dict[str, Any], block: dict[str, Any], currency: str) -> list[dict[str, Any]]:
    """The run beside the runs named in the request."""
    if not ctx["compare"]:
        return []
    try:
        case_of, compare = use("procurement_market.case_of"), use("procurement_market.compare")
    except ImportError:
        return [{"type": "unavailable", "reason": "The cases were not compared.", "requires": "The function Procurement, which this installation does not have."}]
    found = compare([case_of(n) for n in dict.fromkeys([ctx["runName"], *ctx["compare"]])])
    several = len(block["sites"]) > 1
    columns = [*_columns(part="", item=""), *[{"key": f"c{i}", "label": c["label"]} for i, c in enumerate(found["cases"])], *[{"key": f"d{i}", "label": f"{c['label']}, change"} for i, c in enumerate(found["cases"]) if i], {"key": "unit", "label": "Unit"}]
    rows = []
    for r in found["rows"]:
        name = ", ".join(str(p) for p in (r["site"] if several else "", r["item"], r["year"]) if p)
        rows.append({"part": _PARTS[r["part"]], "item": name, "unit": _unit(r["unit"], currency), **{f"c{i}": _number(v) for i, v in enumerate(r["values"])}, **{f"d{i}": _number(v) for i, v in enumerate(r["change"]) if i}})
    return [_table("Cases side by side", columns, rows), _said(*found["notes"])]


def _risk(ctx: dict[str, Any], block: dict[str, Any], currency: str) -> list[dict[str, Any]]:
    risk = block.get("risk")
    if not risk:
        return []
    names = {"Plan": risk["plan"]} | {f"Weight of risk {m['weight']:g}" if m["weight"] is not None else f"CVaR at most {m['most']:g}": m for m in risk["mixes"]}
    rows = [{"mix": n, "signed": m["reason"] or ", ".join(f"{o['offer']} {_number(o['mw'])} MW" + (f" ({_number(o['energyMwh'])} MWh)" if o.get("energyMwh") is not None else "") for o in m["offers"] if o["mw"] > 0) or "nothing", **{k: _number(m[k]) for k in ("expected", "cvar", "best", "worst")}} for n, m in names.items()]
    spread = [{**{k: _number(o[k]) for k in ("planned", "expected", "cvar", "best", "worst")}, "offer": o["offer"]} for o in risk["offers"]]
    figures = {"expected": "Expected", "cvar": f"CVaR at {risk['cvarLevel']:g}", "best": "Lowest", "worst": "Highest"}
    out = [_table(f"Cost in {len(risk['scenarios'])} scenarios ({currency})", _columns(mix="Mix", signed="Signed", **figures), rows)]
    if spread:
        out.append(_table(f"Cost of each contract of the plan ({currency})", _columns(offer="Contract", planned="In the plan", **figures), spread))
    used = [f"{risk['drawn']} scenarios were drawn (seed {risk['seed']}, blocks of {risk['blockHours']:g} h)." if risk["drawn"] else "", f"Stated scenarios: {', '.join(risk['stated'])}." if risk["stated"] else ""]
    spreads = ", ".join(f"{name} {100 * risk[k]:g} %" for k, name in (("priceSpread", "market price"), ("gasPriceSpread", "gas price"), ("loadSpread", "load"), ("volumeSpread", "output of contracts")) if risk[k])
    return [*out, _said(" ".join(u for u in used if u), f"Spread of the level: {spreads}." if spreads else "", *risk["notes"])]


def _limits(ctx: dict[str, Any], block: dict[str, Any], currency: str) -> list[dict[str, Any]]:
    several = len(block["sites"]) > 1
    return [_said(*block["notes"], *(f"{s['site']}: {n}" if several else n for s in block["sites"] for n in s["notes"]))]


BUILDERS = {"purchase-inputs": _of(_inputs), "purchase-plan": _plan, "purchase-bill": _of(_bill), "purchase-cases": _of(_cases), "purchase-risk": _of(_risk), "purchase-limits": _of(_limits)}
TITLES = {"purchase-inputs": "Inputs of the purchase", "purchase-plan": "Purchase plan", "purchase-bill": "Bill", "purchase-cases": "Cases", "purchase-risk": "Risk of the purchase", "purchase-limits": "What the purchase plan does not see"}
QUESTIONS = [
    ("purchase-plan", "What should be signed, and what does it cost?"), ("purchase-bill", "What is each line of the bill?"), ("purchase-cases", "How do the cases differ?"),
    ("purchase-risk", "How far can the cost move, and what would lower that?"), ("purchase-inputs", "What was the plan made from?"), ("purchase-limits", "What was assumed and left out?"),
]
