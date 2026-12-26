"""Who pays for the grid: loans, grants, yearly cost and the debt limit of its owner. All by hand."""

from __future__ import annotations

from typing import Any

import pytest

from backend.market.market.companies import market_ledger, project_finance
from backend.app.exchange import OUTSIDE, ExchangeError, Row, Tables, run_part
from backend.market.structure.stages.market_baseline import line_answer
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import Parts
from backend.market.market.companies.market_ledger.book import net_payments
from backend.market.market.companies.project_finance.grid import Source, recovery
from backend.tests._market_example import dispatch, sheets
from backend.tests.market.structure.test_market_clock import SETTINGS, _go, _rows


def annuity(rate: float, years: int) -> float:
    """Worth of 1 at the end of each year, summed by hand."""
    return sum((1 + rate) ** -t for t in range(1, years + 1))


OWN: Row = {"line": "all", "source": "own", "kind": "own", "share": 1, "rate": 0.1}
BANK: Row = {"line": "all", "source": "bank", "kind": "loan", "share": 1, "rate": 0.1, "years": 2, "provider": "outside"}


def grid(finance: list[Row], *policy: tuple[str, Any, str], plan: float | None = 100, **more: Any) -> Tables:
    """``Grid`` owns NS of 100 MW and may widen it by 200 MW for 10/MW, a year after it begins, over 2 years of life. The plan wants 100 MW by 2031: 1000."""
    return {
        "RAGNAROK_SimActors": [{"actor": "Grid", "type": "grid"}, {"actor": "State", "type": "state"}],
        "buses": [{"name": "N", "zone": "north"}, {"name": "S", "zone": "south"}], "RAGNAROK_SimMarket": [{"name": "pasa_region_column", "value": "zone"}],
        "lines": [{"name": "NS", "bus0": "N", "bus1": "S", "s_nom": 100, "owner": "Grid", "fom_cost": 3}],
        "RAGNAROK_SimLines": [{"line": "NS", "actor": "Grid", "max_mw": 200, "capex": 10, "fixed_cost": 1, "rate": 0.05, "life_years": 2, "lead_years": 1}],
        "RAGNAROK_SimLinePlan": [] if plan is None else [{"line": "NS", "year": 2031, "mw": plan}], "RAGNAROK_SimGridFinance": finance,
        "RAGNAROK_SimPolicies": [{"policy": "p", "instrument": i, "applies_to": "all", "value": v, "unit": u} for i, v, u in policy],
        "state_assets": [{"asset": "NS", "component": "lines", "actor": "Grid", "status": "running", "mw": 100}], "state_loans": [], "state_loan_payments": [],
        "state_accounts": [{"actor": a, "account": k, "value": v, **({"rate": 0} if k == "debt" else {})} for a, k, v in (("Grid", "cash", 5000.0), ("Grid", "debt", 0.0), ("State", "cash", 5000.0), ("State", "debt", 0.0))],
    } | more


def years(tables: Tables, *run: int, decide: float | None = None) -> tuple[Tables, dict[int, list[Row]]]:
    """The yearly step with the answer of the line owners, and the end of each year, one after the other."""
    tables, money = dict(tables), {}
    for year in run:
        step = {"step": 1, "stage": "LT", "start": f"{year}-01-01 00:00", "end": f"{year}-12-31 23:00", "run": "t", "seed": 1, "policy": "p", "weight": 1}
        wants = [{"step": 1, "actor": "Grid", "kind": "expand_line", "subject": "NS", "quantity": decide, "unit": "MW"}] if decide and year == run[0] else []
        tables |= run_part("project_finance", project_finance.run, tables | {"decisions": wants}, step)
        wants += line_answer.answer(tables, step, wants)[0]
        tables |= run_part("project_finance", project_finance.run, tables | {"decisions": wants}, step)
        out = run_part("market_ledger", market_ledger.run, tables, step)
        money[year] = out.pop("ledger")
        tables |= out
        assert sum(net_payments(money[year]).values()) == pytest.approx(0, abs=1e-9)
    return tables, money


def paid(rows: list[Row], reason: str, payer: str = "Grid", receiver: str = OUTSIDE) -> float:
    return sum(r["amount"] for r in rows if (r["reason"], r["payer"], r["receiver"]) == (reason, payer, receiver))


def costs(tables: Tables) -> dict[int, float]:
    return {r["year"]: r["recovery"] for r in tables["state_grid_years"]}


def test_a_line_with_own_money_and_with_a_loan_of_its_life_costs_the_same() -> None:
    """1000 over 2 years at 10 %: 1000 / (1/1.1 + 1/1.21) = 576.19. Operation: 100 x 3 for what stood, 100 x 1 for what was added."""
    level = 1000 / (1 / 1.1 + 1 / 1.21)
    alone, money = years(grid([OWN]), 2030, 2031, 2032, 2033)
    assert costs(alone) == pytest.approx({2030: 0, 2031: level, 2032: level, 2033: 0})
    assert [paid(money[y], "building") for y in money] == [1000, 0, 0, 0] and [paid(money[y], "fixed_cost") for y in money] == [300, 400, 400, 400]
    bank, money = years(grid([BANK]), 2030, 2031, 2032, 2033)
    assert costs(bank) == pytest.approx(costs(alone))
    assert paid(money[2030], "loan", OUTSIDE, "Grid") == 1000
    assert [paid(money[y], "interest") for y in (2030, 2031, 2032)] == pytest.approx([0, 100, (1000 - (level - 100)) * 0.1])
    assert [paid(money[y], "interest") + paid(money[y], "principal") for y in (2031, 2032, 2033)] == pytest.approx([level, level, 0])
    assert [r["debt"] for r in bank["state_grid_years"]] == pytest.approx([1000, 1100 - level, 0, 0], abs=1e-9)


def test_public_money_makes_the_same_line_cheaper() -> None:
    """Half as a grant: half the cost. Half lent at 0 % over 2 years: 250 a year, and the owner's half as before."""
    level = 500 / annuity(0.1, 2)
    given, money = years(grid([OWN], ("grid_grant_share", 0.5, "0-1"), ("grid_grant_payer", "State", "actor")), 2030, 2031)
    assert costs(given)[2031] == pytest.approx(level) and paid(money[2030], "grant", "State", "Grid") == 500
    lent, money = years(grid([OWN], ("grid_loan_share", 0.5, "0-1"), ("grid_loan_rate", 0, "0-1"), ("grid_loan_tenor", 2, "year"), ("grid_loan_lender", "State", "actor")), 2030, 2031)
    assert costs(lent)[2031] == pytest.approx(level + 250) and paid(money[2031], "principal", "Grid", "State") == 250
    whole, _ = years(grid([], ("grid_grant_share", 1, "0-1"), ("grid_grant_payer", "State", "actor"), RAGNAROK_SimGridFinance=[OWN]), 2030, 2031)
    assert costs(whole)[2031] == 0


def test_interest_while_a_line_is_built() -> None:
    """1000 in two halves at the end of two years: 500 x 1.1 + 500 on the first day of operation. A loan shorter than the life is served first."""
    assert Source("x", "own", 1, 0.1).worth(1000, 2) == pytest.approx(1050)
    assert recovery(1000, 1, 2, [Source("a", "own", 0.5, 0.1), Source("b", "loan", 0.5, 0.0, 1)]) == pytest.approx((500 + 500 / 1.1) / annuity(0.1, 2))
    tables = grid([BANK])
    tables["RAGNAROK_SimLines"][0]["lead_years"] = 2
    out, money = years(tables, 2029, 2030, 2031)
    assert [r["drawn"] for r in out["state_loan_payments"]][:2] == pytest.approx([500, 550]) and paid(money[2030], "interest") == pytest.approx(50)
    assert costs(out)[2031] == pytest.approx(1050 / annuity(0.1, 2))


def test_a_debt_limit_holds_a_line_back_until_it_fits() -> None:
    limit = [{"actor": "Grid", "debt_limit": 900}, {"actor": "Grid", "from_year": 2031, "debt_limit": 1000}]
    out, money = years(grid([BANK], RAGNAROK_SimDebtLimits=limit), 2030)
    held, = out["state_grid"]
    assert held["status"] == "held" and "would owe 1000, more than its debt limit of 900" in held["note"]
    assert [a["asset"] for a in out["state_assets"]] == ["NS"] and paid(money[2030], "building") == 0
    out, _ = years(grid([BANK], RAGNAROK_SimDebtLimits=limit), 2030, 2031, 2032)  # it is due again
    assert [(r["investment"], r["status"]) for r in out["state_grid"]] == [("NS 2030", "held"), ("NS 2031", "added")]
    assert out["state_assets"][0]["mw"] == 200
    own = grid([OWN], RAGNAROK_SimDebtLimits=limit)
    assert years(own, 2030)[0]["state_grid"][0]["status"] == "added"  # 5000 in cash
    own["state_accounts"][0]["value"] = 50.0  # 950 would have to be borrowed
    assert years(own, 2030)[0]["state_grid"][0]["status"] == "held"


def test_what_somebody_decides_is_part_of_the_plan() -> None:
    out, _ = years(grid([OWN], plan=100), 2030, decide=100)
    assert [(a["asset"], a["mw"]) for a in out["state_assets"]] == [("NS", 100), ("NS 2030", 100)]
    out, _ = years(grid([OWN], plan=None), 2030, decide=50)
    assert out["state_grid"][0]["cost"] == 500


def test_what_stands_is_recovered_over_the_years_it_has_left() -> None:
    """600 over 3 years at 0 %: 200 a year. A net that is no line of the model states its own operation."""
    stands = [{"asset": "net", "actor": "Grid", "value": 600, "value_year": 2029, "life_years": 3, "fixed_cost": 70}, {"asset": "NS", "actor": "Grid", "value": 0, "value_year": 2030, "life_years": 5}]
    free = BANK | {"rate": 0, "years": 3}
    out, money = years(grid([free], plan=None, RAGNAROK_SimGridAssets=stands), 2030, 2031, 2032)
    assert costs(out) == {2030: 200, 2031: 200, 2032: 0}
    assert [paid(money[y], "principal") for y in money] == [200, 200, 0] and [paid(money[y], "fixed_cost") for y in money] == [370, 370, 370]
    assert [r["debt"] for r in out["state_grid_years"]] == [200, 0, 0]
    del stands[0]["fixed_cost"]
    with pytest.raises(ExchangeError, match="RAGNAROK_SimGridAssets, row 1: fixed_cost is blank"):
        years(grid([free], RAGNAROK_SimGridAssets=stands), 2030)


def test_the_policy_row_goes_by_line_region_and_year() -> None:
    tables = grid([OWN], ("grid_grant_share", 0.5, "0-1"), ("grid_grant_payer", "State", "actor"))
    share = tables["RAGNAROK_SimPolicies"][0]
    for change, grant in (({"region": "south"}, 500), ({"region": "north"}, 500), ({"applies_to": "NS", "value": 0.2, "region": None}, 200), ({"applies_to": "all", "from_year": 2031}, None)):
        share |= change
        if grant is None:
            with pytest.raises(ExchangeError, match="no row of grid_grant_share goes with it for NS in 2030"):
                years(tables, 2030)
        else:
            assert years(tables, 2030)[0]["state_grid"][0]["grant"] == grant


@pytest.mark.parametrize(("finance", "said"), [
    ([OWN | {"share": 0.6}], "add up to 0.6, not 1"),
    ([OWN | {"line": "other"}], "no row for NS or all"),
    ([OWN | {"rate": None}], "rate is blank"),
    ([BANK | {"provider": None}], "provider is blank"),
    ([BANK | {"years": 9}], "longer than the life of 2"),
])
def test_what_is_missing_is_named(finance: list[Row], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        years(grid(finance), 2030)
    tables = sheets()
    tables["RAGNAROK_SimLines"] = grid([])["RAGNAROK_SimLines"]
    tables["RAGNAROK_SimLines"][0] |= {"line": tables["lines"][0]["name"], "actor": "Kepco"}
    tables["RAGNAROK_SimGridFinance"] = finance
    assert any(said.replace("NS", tables["lines"][0]["name"]) in p for p in check_inputs(tables, SETTINGS)["problems"])


def test_without_the_sheet_the_ledger_is_as_it_was_and_with_it_the_clock_says_what_was_held_back() -> None:
    parts = Parts(lambda t, s: {"decisions": []}, dispatch, market_ledger.run, finance=project_finance.run)
    tables = sheets()
    line = tables["lines"][0]["name"]
    tables["RAGNAROK_SimLines"] = [{"line": line, "actor": "Kepco", "max_mw": 200, "capex": 10, "fixed_cost": 1, "rate": 0.05, "life_years": 2, "lead_years": 1}]
    tables["RAGNAROK_SimLinePlan"] = [{"line": line, "year": 2031, "mw": 100}]
    sim, done = _go(tables, parts)
    assert not {"building", "grant"} & {r["reason"] for r in _rows(done, "ledger") if r["subject"].startswith(line)} and not sim.state["tables"]["state_grid"]
    tables["RAGNAROK_SimGridFinance"] = [BANK]
    tables["RAGNAROK_SimDebtLimits"] = [{"actor": "Kepco", "debt_limit": 1}]
    sim, done = _go(tables, parts)
    assert any(f"100 MW of {line} are not begun in 2030" in n for n in done[0].notes)
    del tables["RAGNAROK_SimDebtLimits"]
    sim, done = _go(tables, parts)
    assert paid(_rows(done, "ledger"), "building", "Kepco") == 1000


def test_the_policy_card_shows_the_lines_a_public_share_reaches() -> None:
    from backend.market.policy.support.market_policies.view import policies

    tables = grid([OWN], ("grid_grant_share", 0.5, "0-1"), ("grid_grant_payer", "State", "actor"), RAGNAROK_SimProjects=[])
    said = policies(tables, "p", 2030)
    assert [r["wrong"] for r in said["rows"]] == [None, None] and said["rows"][0]["reaches"] == [{"name": "NS", "kind": "line", "out": False, "by": None}]
    tables["RAGNAROK_SimPolicies"][0]["applies_to"] = "NS"
    assert policies(tables, "p", 2030)["rows"][0]["target"] == "line"
