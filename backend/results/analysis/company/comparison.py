"""Company comparison: capacity, energy, revenue, emissions, NPV, IRR and net margin per owner (``CompanyComparisonCard.tsx``)."""
from __future__ import annotations

from typing import Any

_COMPANY_METRICS = [
    ("npv", "NPV", True, "finance"), ("netMargin", "Net margin/yr", True, "statement"),
    ("irr", "IRR", True, "finance"), ("revenue", "Revenue/yr", True, None),
    ("capacityMW", "Capacity", True, None), ("emissionsTonnes", "Emissions", False, None),
]


def compare_companies(result: dict[str, Any], sort_by: str | None = None) -> dict[str, Any]:
    """Join the per-company breakdown (F1), finance (F2) and statement blocks by name.

    Raises:
        ValueError: ``sort_by`` is none of the metrics. A metric this run has no figures for leaves the order to the first one it has
            (a card keeps its order from one run to the next); ``sortedBy`` says which was used.
    """
    breakdown = result.get("companies") or None
    finance = result.get("companyFinance") or None
    if finance and not finance.get("companies"):  # only notes on why there are no figures
        finance = None
    statement = result.get("companyStatement") or None
    rows: dict[str, dict[str, Any]] = {}

    def get(name: str) -> dict[str, Any]:
        return rows.setdefault(name, {"company": name})

    for c in (breakdown or {}).get("companies") or []:
        r = get(c["company"])
        r.update(capacityMW=c.get("capacityMW"), energyMWh=c.get("energyMWh"),
                 revenue=c.get("revenue"), emissionsTonnes=c.get("emissionsTonnes"))
    for c in (finance or {}).get("companies") or []:
        r = get(c["company"])
        r.update(npv=c.get("npv"), irr=c.get("irr"), paybackYears=c.get("paybackYears"))
    # The breakdown's revenue/energy/emissions are modelled-window sums; the statement's
    # are the same flows annualised (x 8760/H). With a statement, take the annual ones so
    # the row sits on one basis beside "Net margin/yr"; without it, say "window".
    annual = bool(statement)
    for c in (statement or {}).get("companies") or []:
        r = get(c["company"])
        r["netMargin"] = c.get("netMargin")
        r.update(revenue=c.get("revenue"), energyMWh=c.get("energyMWh"), emissionsTonnes=c.get("emissionsTonnes"))

    window_labels = {"revenue": "Revenue (window)", "emissionsTonnes": "Emissions (window)"}
    annual_labels = {"revenue": "Revenue/yr", "emissionsTonnes": "Emissions/yr"}
    metrics = [
        {"key": k, "label": (annual_labels if annual else window_labels).get(k, lbl), "higherBetter": hb}
        for k, lbl, hb, needs in _COMPANY_METRICS
        if needs is None or (needs == "finance" and finance) or (needs == "statement" and statement)
    ]
    if sort_by and sort_by not in (known := [k for k, *_ in _COMPANY_METRICS]):
        raise ValueError(f"The companies cannot be sorted by {sort_by!r}. Options: {', '.join(known)}.")
    key = sort_by if any(m["key"] == sort_by for m in metrics) else metrics[0]["key"]
    higher = next((m["higherBetter"] for m in metrics if m["key"] == key), True)
    data = list(rows.values())
    have = sorted((r for r in data if r.get(key) is not None), key=lambda r: r[key], reverse=higher)
    missing = [r for r in data if r.get(key) is None]
    currency = (
        (breakdown or {}).get("currency") or (finance or {}).get("currency") or (statement or {}).get("currency") or ""
    )
    return {"currency": currency, "sortedBy": key, "metrics": metrics, "companies": have + missing}
