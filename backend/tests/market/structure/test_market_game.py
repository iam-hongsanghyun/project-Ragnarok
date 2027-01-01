"""The offers of a day as a game, with the real power pack, dispatch and ledger, against equilibria worked out by hand.

Two companies of 60 MW and a use of 100 MW for one hour: the dearer offer sells 40 MW and sets the price, the cheaper one sells 60.
Skipped where the installed pack has no game.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.exchange import ExchangeError, Row, Tables
from backend.app.main import app
from backend.app.project_settings import mago_gate
from backend.app.session import model_store, session_store
from backend.market.structure.stages.market_clock import pack, worker
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.market.structure.stages.market_game import jobs
from backend.market.structure.stages.market_game import worker as game_worker
from backend.market.structure.stages.market_game.day import Day, from_opening, rounded
from backend.market.structure.stages.market_game.game import Valued, count, look, play
from backend.market.structure.stages.market_game.settings import clean
from backend.market.structure.stages.market_game.store import GameStore

_installed, _install_reason = mago_gate.mago_installed()
if not _installed:
    pytest.skip(str(_install_reason), allow_module_level=True)


@pytest.fixture(scope="module", autouse=True)
def _enable_mago() -> Any:
    mp = pytest.MonkeyPatch()
    mp.setenv("RAGNAROK_ENABLE_MAGO", "1")
    try:
        yield
    finally:
        mp.undo()

SID = "market-game"
RUN = {"fromYear": 2030, "toYear": 2030, "days": "all", "seed": 7, "actors": "mago"}
DAY = "2030-01-01"
MONEY = "currency/MWh"
THE_FOUR = {(20, 0), (20, 10), (0, 20), (10, 20)}


def market(costs: tuple[float, float] = (10, 10), days: int = 1, line: float | None = None, markups: tuple[float, ...] = (0, 10, 20), **rules: Any) -> Tables:
    """Companies A and B with a plant of 60 MW each, and a use of 100 MW. ``line``: A stands behind a line of that many MW; None = one place."""
    times = [f"2030-01-0{d + 1} 00:00" for d in range(days)]
    home = "S" if line is None else "N"
    out: Tables = {
        "snapshots": [{"snapshot": t, "generators": 1, "objective": 1, "stores": 1} for t in times],
        "buses": [{"name": b, "carrier": "AC", "v_nom": 380} for b in dict.fromkeys((home, "S"))],
        "generators": [{"name": n, "bus": b, "carrier": "gas", "p_nom": 60, "marginal_cost": c, "owner": n.upper()} for n, b, c in (("a", home, costs[0]), ("b", "S", costs[1]))],
        "RAGNAROK_SimActors": [{"actor": a, "type": t} for a, t in (("A", "firm"), ("B", "firm"), ("Users", "user"), ("Pool", "pool"))],
        "RAGNAROK_SimSites": [{"site": "town", "actor": "Users", "bus": "S"}],
        "RAGNAROK_SimDemands": [{"demand": "use", "site": "town", "use": "all", "annual_mwh": 100 * 8760, "shape": "flat"}],
        "RAGNAROK_SimShapes": [{"snapshot": t, "flat": 1} for t in times],
        "RAGNAROK_SimMarket": [{"name": k, "value": v} for k, v in ({"price_rule": "uniform", "offer_rule": "offer", "buyer": "Pool", "constrained_on": "cost",
                                                                     "constrained_off": "none", "price_setting": "units", "payment_rule": "market_price", "missing_offer": "full"} | rules).items()],
        "RAGNAROK_SimRules": [{"applies_to": "firm", "stage": "ST", "decision": "offer", "rule": "offer_against_rivals"}],
        "RAGNAROK_SimRuleValues": [{"applies_to": "firm", "decision": "offer", "name": n, "value": v, "unit": u} for n, v, u in (
            *((f"markup/{k}", m, MONEY) for k, m in enumerate(markups, start=1)), ("price_cap", 200, MONEY), ("looking", 1, "0-1"))],
    }
    if line is not None:
        out["lines"] = [{"name": "ns", "bus0": "N", "bus1": "S", "s_nom": line, "x": 0.1, "r": 0.01}]
    return out


def the_day(tables: Tables, day: str = DAY) -> Day:
    return Day(from_opening(tables, RUN, day))


def played(day: Day, **settings: Any) -> tuple[dict[str, Any], dict[tuple[float, float], Valued], Valued]:
    """The answer, every profile by the markups of A and B, and the day at cost."""
    known: list[Valued] = []
    kept: list[tuple[Valued, bool]] = []
    answer = play(day, clean(settings), known, None, lambda v, at_cost: kept.append((v, at_cost)), lambda: False)
    assert answer is not None and [v for v, at_cost in kept if not at_cost] == known
    return answer, {(float(v.moves["A"]), float(v.moves["B"])): v for v in known}, next(v for v, at_cost in kept if at_cost)


def found(answer: dict[str, Any]) -> set[tuple[float, float]]:
    out: dict[int, dict[str, float]] = {}
    for r in answer["tables"]["equilibria"]:
        out.setdefault(r["equilibrium"], {})[r["player"]] = float(r["move"])
    return {(e["A"], e["B"]) for e in out.values()}


def pays(v: Valued) -> tuple[float, float]:
    return v.payoffs["A"], v.payoffs["B"]


def test_the_four_equilibria_and_what_a_tie_pays() -> None:
    answer, by, base = played(the_day(market()), ask="all")
    assert found(answer) == THE_FOUR and answer["complete"] and len(by) == 9
    for (a, b), v in by.items():
        if a != b:  # price of the dearer less cost, times 40 for it and 60 for the other
            top = max(a, b)
            assert pays(v) == pytest.approx((top * (40 if a > b else 60), top * (40 if b > a else 60))) and v.figures["price"] == {"": 10 + top}
        else:  # PyPSA gives one of them 60 MW and the other 40, whichever; together it is the same
            assert sorted(pays(v)) == pytest.approx([40 * a, 60 * a])
    assert pays(base) == (0, 0) and base.figures == {"price": {"": 10}, "cost": pytest.approx(1000), "lost_mwh": 0}


def test_paid_as_offered_has_one_equilibrium() -> None:
    """Each sells at its own price: 60 MW x the lower markup, 40 x the higher. At 20 and 20 one has 800; undercutting would give it 60 x 10 = 600."""
    answer, by, _ = played(the_day(market(payment_rule="as_offered")), ask="all")
    assert found(answer) == {(20, 20)} and pays(by[20, 10]) == pytest.approx((800, 600))


def test_a_line_limit_takes_two_of_the_equilibria_away() -> None:
    """A at 10, B at 12, so no offers tie. Without a limit the four of before. With 50 MW from A, by zone: the lower offer of A is no longer paid the price
    of B but its own, 50 x its markup, so A asks 20 whatever B does (800 or 1,000 against 500), and B, dearer at 32, asks 0 or 10 (60 x 18 = 1,080 against 1,000)."""
    free, by, _ = played(the_day(market((10, 12), line=500, price_rule="zonal")), ask="all")
    assert found(free) == THE_FOUR and pays(by[10, 10]) == pytest.approx((60 * 12, 40 * 10)) and pays(by[20, 0]) == pytest.approx((40 * 20, 60 * 18))
    tight, by, _ = played(the_day(market((10, 12), line=50, price_rule="zonal")), ask="all")
    assert found(tight) == {(20, 0), (20, 10)}
    assert pays(by[10, 20]) == pytest.approx((500, 1000)) and pays(by[20, 20]) == pytest.approx((1000, 1000)) and by[10, 20].figures["price"] == {"N": 20, "S": 32}


# the search alone, on payoffs by hand


class ByHand(Day):
    """The day with a dispatch by hand: cheapest first, equal offers in proportion, one price."""

    asked = 0

    def value(self, decisions: list[Row]) -> tuple[Tables, dict[str, float], dict[str, Any]]:
        self.asked += 1
        price = {str(d["subject"]): float(d["price"]) for d in decisions if d["kind"] == "offer"}
        top = max(price.values())
        mw = {g: (50.0 if len(set(price.values())) == 1 else 40.0 if p == top else 60.0) for g, p in price.items()}
        rows = [{"asset": g, "snapshot": f"{DAY} 00:00", "cost": 10.0} for g in price]
        return {"dispatch": rows}, {g.upper(): (top - 10) * mw[g] for g in price}, {}


@pytest.fixture(scope="module")
def by_hand() -> ByHand:
    return ByHand(from_opening(market(), RUN, DAY))


def test_the_count_said_before_is_not_passed(by_hand: ByHand) -> None:
    settings = {"ask": "least", "randomStarts": 2, "seed": 3}
    by_hand.asked = 0
    said = look(by_hand, settings)
    assert said["companies"] == {"A": [0, 10, 20], "B": [0, 10, 20]} and said["combinations"] == 9 and by_hand.asked == 0
    answer, by, _ = played(by_hand, **settings)
    assert by_hand.asked == len(by) + 1 <= said["most"] <= 10
    ends = {tuple(float(r["move"]) for r in answer["tables"]["points"] if r["start"] == s["start"]): s["result"] for s in answer["tables"]["starts"]}
    assert set(ends.values()) <= {"settled", "going round"} and all(at in THE_FOUR for at, how in ends.items() if how == "settled")


def test_a_stopped_search_goes_on_without_doing_a_dispatch_twice(by_hand: ByHand) -> None:
    kept: list[tuple[Valued, bool]] = []
    by_hand.asked = 0
    assert play(by_hand, {"ask": "all"}, [], None, lambda v, c: kept.append((v, c)), lambda: len(kept) > 3) is None
    assert by_hand.asked == len(kept) == 4  # three profiles and the day at cost
    known, base = [v for v, c in kept if not c], next(v for v, c in kept if c)
    answer = play(by_hand, {"ask": "all"}, known, base, lambda v, c: kept.append((v, c)), lambda: False)
    assert answer is not None and found(answer) == THE_FOUR and by_hand.asked == len(kept) == 10


def test_a_market_that_refuses_offers_at_cost_is_a_remark(by_hand: ByHand, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(decisions: list[Row], dispatch: list[Row]) -> list[Row]:
        raise ExchangeError("price 10 is below price_floor 15")

    monkeypatch.setattr(by_hand, "at_cost", refused)
    answer, by, base = played(by_hand, ask="all")
    assert base.figures == {"error": "price 10 is below price_floor 15"} and base.payoffs == {} and found(answer) == THE_FOUR and len(by) == 9


def test_the_tools_ask_before_they_dispatch_or_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    server = pytest.importorskip("backend.mcp.server")
    from backend.mcp.tools.structure import market_game as tools

    calls: list[tuple[str, Any]] = []

    class Client:
        def __getattr__(self, name: str) -> Any:
            async def call(asked: Any = None) -> dict[str, Any]:
                calls.append((name, asked))
                return {"count": {"most": 10}, "day": DAY, "done": 3, "valued": [1]}

            return call

    monkeypatch.setattr(server, "_client", Client())
    monkeypatch.setenv("RAGNAROK_MCP_AUTONOMY", "confirm")
    asked = {"day": DAY, "run": "r", "settings": {"ask": "least"}}
    assert "at most 10 dispatches" in str(asyncio.run(tools.start_market_game(**asked)))
    assert "with 3 dispatches" in str(asyncio.run(tools.delete_market_game("g")))
    assert "valued" not in asyncio.run(tools.get_market_game("g")) and "valued" in asyncio.run(tools.get_market_game("g", include_valued=True))
    assert not {"start_market_game", "delete_market_game"} & {name for name, _ in calls}
    asyncio.run(tools.start_market_game(**asked, confirm=True))
    asyncio.run(tools.delete_market_game("g", confirm=True))
    assert calls[-2:] == [("start_market_game", asked), ("delete_market_game", "g")]


def test_the_bound_of_a_long_search() -> None:
    lists, defaults = {a: [0.0, 1.0, 2.0, 3.0, 4.0] for a in "ABCDEFGH"}, {"turn": "in turn", "most_rounds": 3, "random_starts": 0, "ask": "round"}
    assert count(lists, {"ask": "all"}, defaults)["most"] == 5**8 + 1
    assert count(lists, {}, defaults)["most"] == 1 + 32 + 3 * 7 * 32 + 1
    assert count(lists, {"ask": "least", "randomStarts": 1}, defaults)["most"] == 2 * (1 + 3 * 32) + 1
    assert count(lists, {"turn": "at once"}, defaults)["most"] == 3 * 33 + 1


def test_payoffs_are_rounded_only_when_that_is_stated() -> None:
    assert rounded(1200.0004, None) == 1200.0004 and rounded(1200.0004, 0.01) == 1200.0 and rounded(1249, 100) == 1200


def test_what_cannot_be_played_is_said() -> None:
    with pytest.raises(ExchangeError, match="offer_rule is not offer"):
        the_day(market(offer_rule="cost"))
    with pytest.raises(ExchangeError, match="2031-01-01 is no simulated day"):
        the_day(market(), "2031-01-01")
    tables = market()
    tables["RAGNAROK_SimRules"][0]["rule"] = "offer_at_cost"
    with pytest.raises(ExchangeError, match="no company offers by a rule with a list of markups"):
        look(the_day(tables), {})
    for wrong in ({"ask": "some"}, {"gain": -1}, {"mostRounds": 0}, {"roundTo": 0}, {"nothing": 1}):
        with pytest.raises(ValueError, match=next(iter(wrong))):
            clean(wrong)


def test_a_pack_that_is_missing_or_too_old_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    find = pack.importlib.util.find_spec
    monkeypatch.setattr("backend.market.structure.stages.market_clock.pack.importlib.util.find_spec", lambda name: None if name == "mago_ragnarok.game" else find(name))
    with pytest.raises(ExchangeError, match="power pack mago-ragnarok is older than the offers game needs"):
        pack.game_defaults()
    monkeypatch.setattr("backend.market.structure.stages.market_clock.pack.importlib.util.find_spec", lambda name: None)
    with pytest.raises(ExchangeError, match=r"offers game: Mago \(MAGOHalmi\) is not installed"):
        pack.game_defaults()


# over HTTP, from a stored run


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "sessions")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    return TestClient(app)


def _content(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def test_a_day_of_a_stored_run_is_played_and_the_run_stays(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    tables = market(days=2)
    sim = Simulation(tables, RUN, resolve(tables, "mago"), "r")
    store = RunStore.create("r", tables, {"title": "r", "session": SID, "settings": RUN, "steps": len(sim.plan)})
    before = {}
    while not sim.finished:
        state = sim.state
        done = sim.advance()
        store.save(done, state, sim.state, 0.0)
        if done.entry.stage == "ST":
            before[done.entry.start[:10]] = state
    assert list(before) == [DAY, "2030-01-02"] and all(store.state_before(d) == s for d, s in before.items())
    store.set(status="done")
    model_store.save_model(SID, tables)
    run = _content(store.path)

    asked = {"sessionId": SID, "run": "r", "day": "2030-01-02"}
    assert client.post("/api/market/games/check", json=asked | {"day": "2030-01-05"}).status_code == 409
    assert client.post("/api/market/games/check", json=asked | {"run": "x"}).status_code == 404
    kept = client.post("/api/market/games/settings", json={"sessionId": SID, "settings": {"ask": "least", "gain": 1}}).json()["settings"]
    assert kept == {"ask": "least", "gain": 1} and "ragnarok:market:game" in (model_store.get_app_state(SID) or {})
    said = client.post("/api/market/games/check", json=asked).json()["count"]
    assert said["ask"] == "least" and said["most"] == 10

    # stopped at once, then gone on with in a process of its own
    monkeypatch.setattr(jobs, "_launch", lambda s: s.set(status="starting"))
    game = client.post("/api/market/games", json=asked).json()["game"]
    GameStore(game).set(stop=True)
    assert game_worker.work(game) == "stopped"
    assert client.get(f"/api/market/games/{game}").json()["done"] == 0
    monkeypatch.undo()  # with it the switch that conftest takes as on, so the project states it
    monkeypatch.setattr(session_store, "SESSION_DIR", store.path.parents[1] / "sessions")
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(store.path.parents[1]))
    model_store.set_app_state(SID, {"project_ragnarok_settings": '{"showExperimental": true}'}, replace=False)
    assert client.post(f"/api/market/games/{game}/continue").status_code == 200
    until = time.time() + 110
    while (now := client.get(f"/api/market/games/{game}").json())["status"] in ("starting", "running") and time.time() < until:
        time.sleep(0.5)
    assert (now["status"], now["error"]) == ("done", None) and now["done"] == len(now["valued"]) + 1 <= said["most"]
    result = now["result"]
    end = result["starts"][0]
    assert end["result"] == "settled" and tuple(c["markup"] for c in end["at"]["companies"]) in THE_FOUR
    assert end["at"]["price"] == {"": 30} and result["at_cost"]["price"] == {"": 10} and "2030-01-02 and the markups in the lists only" in result["holds"]
    assert client.get("/api/market/games").json()["games"][0]["game"] == game
    assert _content(store.path) == run
    assert client.delete(f"/api/market/games/{game}", headers={"X-Ragnarok-Session": SID}).status_code == 200 and client.get(f"/api/market/games/{game}").status_code == 404


def test_a_run_of_an_earlier_version_says_why_it_cannot_go_back(client: TestClient) -> None:
    tables = market()
    sim = Simulation(tables, RUN, resolve(tables, "mago"), "r")
    store = RunStore.create("r", tables, {"title": "r", "session": SID, "settings": RUN, "steps": len(sim.plan)})
    with closing(sqlite3.connect(store.path)) as db, db:
        db.executescript("DROP TABLE _days; DROP TABLE _parts;")
    assert worker.work("r") == "done"
    model_store.save_model(SID, tables)
    answer = client.post("/api/market/games/check", json={"sessionId": SID, "run": "r", "day": DAY})
    assert answer.status_code == 409 and "before the state of each day was kept" in answer.json()["detail"]


def test_the_check_refuses_what_the_game_would_stop_at(client: TestClient) -> None:
    model_store.save_model(SID, market())

    def said(**settings: Any) -> str:
        answer = client.post("/api/market/games/check", json={"sessionId": SID, "day": DAY, "runSettings": RUN, "settings": settings})
        assert answer.status_code == 422, answer.json()
        return answer.json()["detail"]

    assert said(order="A, Nobody") == "order: 'A, Nobody' must name each company that plays once (A, B), or be random"
    assert said(starts=[{"start": 1, "player": "A", "move": 77}]) == "starts: start 1 gives A the markup 77, which is not in its list: 0, 10, 20"
    assert said(starts=[{"start": 1, "player": "A", "move": 20}]) == "starts: start 1 has no markup of B"
