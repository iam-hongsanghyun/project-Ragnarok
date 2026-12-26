"""The capacities LT chose on the log: applied again they replace each other, and the capacities of before and the extendable assets come back."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.app.session import session_store
from backend.results.results.history import run_store
from backend.tests._base_model import changed
from backend.tests._log_check import Session

Apply = Callable[..., Any]
#: What two LT runs chose, as :func:`backend.market.structure.stages.chain.capacities.read` gives it: gas and battery were extendable, coal was not.
CHOSEN = {"first": {"gas": 75.0, "battery": 12.5, "coal": 100.0}, "second": {"gas": 30.0, "battery": 40.0, "coal": 90.0}}


def bundle(run: str) -> dict[str, Any] | None:
    rows = [{"component": "storage_units" if n == "battery" else "generators", "name": n, "value": v, "before": 0.0, "unit": "MW", "carrier": ""} for n, v in CHOSEN.get(run, {}).items()]
    return {"result": {"chainCapacities": {"rows": rows}}} if rows else None


@pytest.fixture()
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    from backend.mcp import experimental, server

    async def _always_enabled(_client: Any) -> bool:
        return True

    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(run_store, "get_run_analytics", bundle)
    # apply_chain_capacities is gated as experimental; allow it without mutating session app_state.
    monkeypatch.setattr(experimental, "is_experimental_enabled", _always_enabled)
    monkeypatch.setattr(server, "is_experimental_enabled", _always_enabled)
    model = changed("generators", "gas", p_nom_extendable=True)
    model["storage_units"] = [{"name": "battery", "bus": "grid", "carrier": "battery", "p_nom": 5, "max_hours": 2, "p_nom_extendable": True}]
    yield Session("lt-log", model, monkeypatch)


@pytest.fixture(params=["route", "tool"])
def apply(request: pytest.FixtureRequest, session: Session) -> Apply:
    if request.param == "route":
        return lambda run, **more: session.post("chain/capacities/apply", run=run, **more)
    return lambda run, **more: session.tool("apply_chain_capacities", run=run, **more)


def test_applied_again_replaces_and_the_original_comes_back(session: Session, apply: Apply) -> None:
    before = session.model()
    apply("second")
    once = session.model()
    answer = apply("first")
    assert set(answer) - {"experimental", "experimentalWarning"} == {"run", "capacities", "applied"} and answer["applied"]
    assert (session.cell("generators", "gas", "p_nom"), session.cell("storage_units", "battery", "p_nom")) == (75, 12.5)
    apply("second")
    assert session.model() == once
    assert session.cell("generators", "gas", "p_nom_extendable") is False and session.cell("storage_units", "battery", "p_nom_extendable") is False
    assert session.cell("generators", "coal", "p_nom") == 90 and "p_nom_extendable" not in next(r for r in before["generators"] if r["name"] == "coal")
    for part, cells in (("generation", [["gas", "coal"], ["gas"]]), ("storage", [["battery"], ["battery"]])):
        assert [e["kind"] for e in session.lines(part)] == ["lt_capacity", "lt_extendable"]
        assert [[c["name"] for c in e["cells"]] for e in session.lines(part)] == cells
        assert "second" in session.lines(part)[0]["text"]
    session.open_again()
    session.post("function-log/back", function="generation")
    assert session.cell("storage_units", "battery", "p_nom") == 40  # the log of another part
    session.tool("go_back_in_log", function="storage")
    assert session.model() == before


@pytest.mark.parametrize("which", [0, 1])
def test_capacity_and_switch_go_together(session: Session, which: int) -> None:
    before = session.model()
    session.post("chain/capacities/apply", run="first", names=["gas"])
    session.tool("remove_log_entry", function="generation", entry_id=session.lines("generation")[which]["id"])
    assert session.model() == before and session.lines("generation") == []


def test_only_the_named_assets_are_replaced(session: Session, apply: Apply) -> None:
    before = session.model()
    apply("first")
    apply("second", names=["coal"])
    assert [session.cell("generators", n, "p_nom") for n in ("coal", "gas")] == [90, 75]
    session.post("function-log/back", function="generation")
    session.post("function-log/back", function="storage")
    assert session.model() == before


def test_a_capacity_that_stays_the_same_still_keeps_the_switch(session: Session) -> None:
    session.post("session/model", model=changed("generators", "gas", p_nom=75, p_nom_extendable=True))
    before = session.model()
    session.post("chain/capacities/apply", run="first", names=["gas"])
    assert session.cell("generators", "gas", "p_nom_extendable") is False
    session.post("function-log/back", function="generation")
    assert session.model() == before


def test_a_preview_and_a_refusal_write_nothing(session: Session) -> None:
    before = session.model()
    session.post("chain/capacities/apply", run="first", apply=False)
    assert session.model() == before and session.lines("generation") == []
    session.post("session/model", model={**before, "storage_units": []})
    without = session.model()
    for apply in (True, False):
        answer = session.api.post("/api/chain/capacities/apply", json={"sessionId": session.name, "run": "first", "apply": apply})
        assert answer.status_code == 400 and "has no storage_units battery" in answer.json()["detail"]
    assert session.model() == without and session.lines("generation") == []
