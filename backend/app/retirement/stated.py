"""Carry out a stated closing in the market simulation: a decision to retire a whole plant, now or in the year it names.

Whether that year has come is said by :func:`.age.closed_in`."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from .closings import ECONOMICS, RULE_COLUMN

Row = dict[str, Any]


def retire(decisions: Iterable[Any], assets: list[Row], year: int, year_of: Callable[[Any, int], int], sheet: str) -> None:
    """Retire whole plants now, or in the year the decision names.

    Args:
        decisions: the cells of each decision to retire (``row``, ``number_in``, ``stop``).
        assets: ``state_assets``, changed in place.
        year: the year of the step.
        year_of: the year a decision names; the year of the step where it names none.
        sheet: name of the table of ``assets``, for the messages.
    """
    for c in decisions:
        asset = next((a for a in assets if str(a["asset"]) == str(c.row["subject"])), None)
        if asset is None:
            raise c.stop(f"{sheet} has no asset {c.row['subject']!r}")
        if str(asset["actor"]) != str(c.row["actor"]):
            raise c.stop(f"{c.row['actor']} does not own {asset['asset']}; {asset['actor']} does")
        when = year_of(c, year)
        if asset["status"] == "retired" and asset.get("retire_year") == when:
            continue
        if asset["status"] not in ("running", "mothballed"):
            raise c.stop(f"{asset['asset']} is {asset['status']}; only a plant that has come online can be retired")
        if when < year:
            raise c.stop(f"time is {when}, before the year of the step {year}")
        if abs(c.number_in("quantity") - float(asset["mw"])) > 1e-9 * float(asset["mw"]):
            raise c.stop(f"quantity is {c.row['quantity']} MW, but {asset['asset']} has {asset['mw']} MW. A plant retires as a whole")
        asset["retire_year"], asset[RULE_COLUMN] = when, ECONOMICS
        if when == year:
            asset["status"] = "retired"
