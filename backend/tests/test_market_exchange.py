"""Checks of the tables the market simulation exchanges."""

from __future__ import annotations

import pytest

from backend.app.market.exchange import (
    WRITES,
    ExchangeError,
    check,
    definitions,
    run_part,
)

ACTOR = {"actor": "GenA", "type": "generator"}


@pytest.mark.parametrize(("rows", "said"), [
    ([{"actor": "GenA"}], "row 1: type is blank"),
    ([ACTOR, {"actor": "GenB", "type": float("nan")}], "row 2: type is blank"),
    ([{**ACTOR, "colour": 1}], "row 1: unknown column colour"),
    ([ACTOR, ACTOR], "row 2: same actor as row 1"),
])
def test_a_broken_table_is_refused_by_row_and_column(rows, said) -> None:
    with pytest.raises(ExchangeError, match=said):
        check("RAGNAROK_SimActors", rows)


def test_zero_is_a_value_and_shapes_are_open() -> None:
    check("state_accounts", [{"actor": "Kepco", "account": "cash", "value": 0}])
    check("RAGNAROK_SimShapes", [{"snapshot": "2030-01-01", "homes": 1}])


def test_a_part_writes_only_its_own_tables() -> None:
    with pytest.raises(ExchangeError, match="market_ledger does not write prices"):
        run_part("market_ledger", lambda tables, step: {"prices": []}, {}, {})


def test_every_exchanged_table_has_a_writer() -> None:
    wanted = {n for n, t in definitions().items() if t["part"] != "input"}
    assert {n for names in WRITES.values() for n in names} == wanted
