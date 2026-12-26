"""Annual budgets on the log: applied again they are computed from the budgets of then, and the values of before come back."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.app.session import session_store
from backend.tests._base_model import YEARS, changed
from backend.tests._log_check import Session

BUDGETS = [("generators", "coal", "e_sum_max", 700.0), ("generators", "gas", "e_sum_max", 300.0), ("generators", "gas", "e_sum_min", 50.0), ("global_constraints", "co2", "constant", 600.0)]


@pytest.fixture()
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    model = changed("generators", "coal", e_sum_max=900)
    model["global_constraints"] = [{"name": "co2", "type": "primary_energy", "carrier_attribute": "co2_emissions", "sense": "<=", "constant": 5000}]
    made = Session("budget-log", model, monkeypatch)
    budget(made)
    yield made


def budget(session: Session, factor: float = 1.0) -> None:
    """The budgets per year that come to ``factor`` times the values of :data:`BUDGETS` in the run."""
    for component, name, attribute, value in BUDGETS:
        session.post("annual-budgets/set", component=component, name=name, attribute=attribute, annual=factor * value / YEARS)


def values(session: Session) -> list[Any]:
    return [session.cell(sheet, name, column) for sheet, name, column, _v in BUDGETS]


@pytest.fixture(params=["route", "tool"])
def apply(request: pytest.FixtureRequest, session: Session) -> Callable[[], Any]:
    return (lambda: session.post("annual-budgets/apply")) if request.param == "route" else (lambda: session.tool("apply_annual_budgets"))


def test_applied_again_replaces_and_the_original_comes_back(session: Session, apply: Callable[[], Any]) -> None:
    want = [v for *_, v in BUDGETS]
    before = session.model()
    budget(session, 2)
    apply()
    assert values(session) == pytest.approx([2 * v for v in want])
    budget(session)
    answer = apply()
    assert set(answer) == {"table", "notes", "sheetsWritten"} and answer["sheetsWritten"] == ["generators", "global_constraints"]
    once = session.model()
    assert values(session) == pytest.approx(want)
    apply()
    assert session.model() == once
    lines = {part: session.lines(part) for part in ("generation", "policy")}
    assert [(e["kind"], e["column"], [c["name"] for c in e["cells"]]) for e in lines["generation"]] == [("annual_budget", "e_sum_max", ["coal", "gas"]), ("annual_budget", "e_sum_min", ["gas"])]
    assert [(e["column"], e["cells"][0]["original"]) for e in lines["policy"]] == [("constant", 5000)]
    session.open_again()
    session.post("function-log/remove", function="generation", entry=lines["generation"][0]["id"])
    assert values(session) == [900, None, pytest.approx(50), pytest.approx(600)]
    session.post("function-log/back", function="generation")
    session.tool("go_back_in_log", function="policy")
    assert {s: rows for s, rows in session.model().items() if s != "RAGNAROK_AnnualBudgets"} == {s: rows for s, rows in before.items() if s != "RAGNAROK_AnnualBudgets"}
    assert values(session) == [900, None, None, 5000]


def test_without_budgets_nothing_is_written(session: Session, apply: Callable[[], Any]) -> None:
    session.post("session/model", model=changed("generators", "coal", e_sum_max=900))
    assert apply()["sheetsWritten"] == [] and session.lines("generation") == []
