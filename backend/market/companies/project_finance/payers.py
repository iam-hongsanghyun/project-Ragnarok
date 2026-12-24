"""Who pays for a policy: what each instrument costs somebody else, as present value at the payer's own discount rate. Per MW.

Algorithm:
    $$V[x] = \\sum_t \\frac{x_t}{(1+\\rho)^t},\\quad C_{support} = V[s_u b],\\quad C_{loan} = \\sum_\\tau \\frac{L_\\tau}{(1+\\rho)^\\tau} - V[S],\\quad
      C_{guarantee} = V[(\\phi\\,PD\\,LGD - f)\\,b],\\quad C_{CfD} = V[(P^{strike} - SMP)\\,Q],\\quad C_{REC} = V[w\\,P^{REC} Q^m]$$
    ASCII: V[x] = sum x/(1+rho)^t; support = V[s*b]; policy loan = sum L/(1+rho)^tau - V[S]; guarantee = V[(phi*PD*LGD - f)*b];
    CfD = V[(P_strike - SMP)*Q]; REC = V[w*P_REC*Q_market]

    Symbols: rho discount rate of the payer [1/yr]; b balance of the domestic part of the market loan at the start of the year, L lent and S service of the
    policy loan [currency/MW]; s_u interest support, f guarantee fee [1/yr]; Q energy under the CfD, Q_market energy without a contract [MWh/MW/yr].

Support and fee on the interest during building are counted on the start-up day. Losses are counted from the start-up day: the default rate belongs to the
years in which the loan is served. Taxes paid by the project are not in it.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use

from .cashflow import CashFlow, price_path
from .inputs import Setup

discount_factors = use("discounting.discount_factors")
present_value = use("discounting.present_value")

PUBLIC = "public"


def who_pays(s: Setup, flow: CashFlow, smp: float | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """The outlays of others, worth on the start-up day (currency/MW). A negative one is income.

    Args:
        s: The project under a policy.
        flow: Its cash flow at the needed price: the loan that is supported and guaranteed.
        smp: Market price of the outlook without certificates, in money of the start-up day (currency/MWh); ``None`` = no outlook.
        base: The result for the comparison policy: the certificates paid there are booked as avoided.
    """
    if s.payer_rate is None:
        return {"rate": None, "items": [], "total": None, "total_with_risk_price": None, "missing": "payer_discount_rate is blank in RAGNAROK_SimFinance"}
    r, life = s.payer_rate, s.terms.life
    worth = discount_factors(r, np.arange(1.0, life + 1))
    paid_in = float((s.terms.index(flow.spend_times) * discount_factors(r, flow.spend_times)).mean())
    items: list[dict[str, Any]] = []
    missing: list[str] = []

    def add(item: str, payer: str, value: float) -> None:
        items.append({"item": item, "payer": payer, "value": float(value)})

    if s.terms.subsidy:
        add("investment_subsidy", PUBLIC, s.terms.subsidy * paid_in)
    if s.public_connection:
        add("public_connection", PUBLIC, s.public_connection * paid_in)

    loans = {x.name: x for x in s.terms.loans}
    total = float(flow.spend.sum())
    if flow.drawn > 0 and "market" in flow.balances:
        rate, home = loans["market"].rate, 1 - s.foreign_share
        lent = flow.drawn * loans["market"].share / total * flow.spend
        balance = float((flow.balances["market"][:-1] * worth).sum()) * home

        def while_building(extra: float) -> float:
            """What a payer adds to the interest of the building years, for the lender to earn ``extra`` more."""
            return present_value(rate + extra, lent, flow.spend_times) - present_value(rate, lent, flow.spend_times)

        if s.support:
            add("interest_support", PUBLIC, s.support * balance + while_building(home * s.support))
        if s.guaranteed:
            add("guarantee_mean_loss", PUBLIC, s.guaranteed * s.default_rate * s.loss_share * balance)
        if s.fee:
            add("guarantee_fee", PUBLIC, -s.fee * balance + while_building(-home * s.fee))
    if flow.drawn > 0 and "policy" in flow.balances:
        lent = flow.drawn * loans["policy"].share / total * flow.spend
        add("policy_loan", s.policy_lender, present_value(r, lent, flow.spend_times) - float((flow.services["policy"] * worth).sum()))
    if any(s.sale.cfd):
        if smp is None:
            missing.append("the CfD needs the market price of RAGNAROK_SimOutlooks")
        else:
            gap = np.asarray(s.sale.cfd_price) - price_path(s.terms, smp)
            add("cfd", ", ".join(s.sale.cfd_buyers), float((np.asarray(s.sale.cfd) * gap * worth).sum()))
    if s.rec:
        add("rec_payment", s.rec_payer, float((s.terms.energy * (1 - np.asarray(s.sale.covered)) * price_path(s.terms, s.rec) * worth).sum()))
    for x in (base or {}).get("items", []):
        if x["item"] == "rec_payment" and x["value"]:
            add("avoided_rec_payment", x["payer"], -x["value"])

    mean = None if missing else sum(x["value"] for x in items)
    risk = s.guaranteed * s.risk_price * balance if s.guaranteed and flow.drawn > 0 and "market" in flow.balances else 0.0
    return {"rate": r, "items": items, "guarantee_risk_price": risk, "total": mean, "total_with_risk_price": None if mean is None else mean + risk,
            "missing": "; ".join(missing) or None}
