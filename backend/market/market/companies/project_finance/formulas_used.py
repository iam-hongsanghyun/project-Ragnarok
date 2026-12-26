"""Which of the formulas of ``backend/app/finance`` stand behind the finance of a project."""
from __future__ import annotations

from .inputs import Setup


def used_by(s: Setup, from_risk: bool) -> list[str]:
    """The formulas behind the finance of one project, in the order of the steps from risk to who pays."""
    risk, loan = s.risk, bool(s.terms.loans)
    way = risk if from_risk else s.equity_risk.volatility if s.equity_risk else None
    chosen = {
        "cfads": True, "public_connection": s.public_connection > 0, "rec_income": s.rec > 0, "certificate_income": any(s.certificates), "carbon_cost": s.carbon_price > 0,
        "carbon_floor": any(c.floor is not None for c in s.terms.carbon), "carbon_paid": bool(s.terms.carbon), "carbon_offer": bool(s.terms.carbon),
        "cfads_cv": way is not None and way.stated_cv is None, "mixed_cv": way is not None and way.stated_cv is not None and any(s.sale.covered),
        "shortfall_chance": from_risk, "default_rate": from_risk, "spread": from_risk, "stated_spread": loan and not from_risk and any(s.sale.covered),
        "market_loan_rate": loan, "foreign_rate": loan and s.foreign_share > 0, "required_dscr": from_risk and risk is not None and risk.accepted is not None,
        "debt_size": loan, "fixed_point": from_risk, "equity_return": s.equity_risk is not None, "needed_price": True, "wacc": True, "wacc_first_year": True, "present_value": s.payer_rate is not None,
        "policy_loan_cost": s.payer_rate is not None and any(x.name == "policy" for x in s.terms.loans),
        "guarantee_cost": loan and (s.guaranteed > 0 or s.fee > 0), "guarantee_risk": loan and s.guaranteed > 0,
        "ppa_price": any(s.sale.ppa), "cfd": s.payer_rate is not None and any(s.sale.cfd), "avoided_rec": s.payer_rate is not None and s.rec > 0,
    }
    return [name for name, used in chosen.items() if used]
