r"""Seasonal line ratings on the log of the network (:mod:`backend.app.log`), by the rule of PyPSA's ``Lines.apply_seasonal_rating``.

Algorithm:
    $$ u'_{l,t} = u_{l,t}\,\frac{R_{l,s(t)}}{S_l} \;\; (\text{compose}), \qquad u'_{l,t} = \frac{R_{l,s(t)}}{S_l} \;\; (\text{overwrite}) $$

    ASCII: new = old * rating / s_nom, or rating / s_nom.

    Symbols: u limit of line l at snapshot t as a share of S, ``lines-s_max_pu`` and where that is blank the ``s_max_pu`` of the line [1]; R rating of the
    season s(t), or of the month of t where twelve ratings are given, summer when the month of t is a summer month and winter otherwise [MVA]; S ``s_nom`` of the line when the rating is applied [MVA].
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

is_given = use("required_inputs.message_is_given")
missing = use("required_inputs.message_missing")

kinds = use("log_app.kinds")
store = use("log_app.store")
number = use("log_app.number")
parse_snapshot_labels = use("network_engine.parse_snapshot_labels")

FUNCTION, SOURCE = "network", "Seasonal line rating"
RATING, SHEET = "seasonal_rating", "lines-s_max_pu"


def _effect(values: np.ndarray, static: float, p: dict[str, Any]) -> np.ndarray:
    """``static``: the ``s_max_pu`` of the line, which counts where the series is blank."""
    shares, month = p["shares"][p["name"]], np.asarray(parse_snapshot_labels(list(p["stamps"])).month)
    share = np.asarray(shares)[month - 1] if len(shares) == 12 else np.where(np.isin(month, p["summer_months"]), *shares)
    return np.where(np.isnan(values), static, values) * share if p["compose"] else share


def _words(p: dict[str, Any]) -> str:
    if all(len(s) == 12 for s in p["shares"].values()):
        return f"{'x' if p['compose'] else '='} rating of the month / s_nom"
    return f"{'x' if p['compose'] else '='} seasonal rating / s_nom, summer in months {', '.join(map(str, p['summer_months']))}"


kinds.register(RATING, _effect, _words)


WHERE = "Network > Line rating"


def _shares(book: Book, ratings: dict[str, dict[str, float | None]]) -> tuple[dict[str, list[float]], dict[str, float]]:
    """``{line: [summer, winter] / s_nom}``, or the twelve months of a line that has them, and the static ``s_max_pu`` of each line, or a ``ValueError`` for what PyPSA refuses."""
    if not book.rows("lines"):
        raise ValueError("The model has no lines.")
    if not ratings:
        raise ValueError("ratings is empty; pass {line: {summer, winter}}.")
    rows = {str(r.get("name") or "").strip(): r for r in book.rows("lines") or []}
    if unknown := [n for n in ratings if n not in rows]:
        raise ValueError(f"The model has no line {', '.join(map(repr, unknown))}.")
    shares, static = {}, {}
    for name, rating in ratings.items():
        keys = ("summer", "winter") if "summer" in rating or "winter" in rating else tuple(str(m) for m in range(1, 13))
        if set(rating) != set(keys):
            raise ValueError(f"ratings[{name!r}] must have 'summer' and 'winter' MVA values, or one for each month, '1' to '12'. Enter them in {WHERE}.")
        if blank := [k for k in keys if not is_given(rating[k])]:
            raise missing(f"The rating of the line {name!r} in MVA for {', '.join(blank)} (ratings)", WHERE)
        if not all(rating[k] > 0 for k in keys):
            raise ValueError(f"The ratings of {name!r} must be above zero.")
        s_nom, s_max_pu = number(rows[name].get("s_nom")), number(rows[name].get("s_max_pu"))
        if not s_nom > 0:
            raise ValueError(f"The line {name!r} needs an s_nom above zero: the limit is rating / s_nom.")
        shares[name] = [rating[k] / s_nom for k in keys]
        static[name] = 1.0 if math.isnan(s_max_pu) else s_max_pu  # 1 is the default of PyPSA
    return shares, static


def rate(book: Book, ratings: dict[str, dict[str, float | None]], summer_months: list[int] | None, compose: bool, mode: str) -> dict[str, Any]:
    """Write ``lines-s_max_pu`` from ratings ``{line: {"summer": MVA, "winter": MVA}}`` or ``{line: {"1": MVA, ... "12": MVA}}``; ``s_nom`` stays."""
    if not book.rows("snapshots"):
        raise ValueError("The model has no snapshots; seasonal ratings need datetime snapshots.")
    shares, static = _shares(book, ratings)
    months = sorted({int(m) for m in summer_months or []})
    if any(not 1 <= m <= 12 for m in months):
        raise ValueError(f"summerMonths {months} must be month numbers, 1 to 12.")
    if not months and any(len(s) == 2 for s in shares.values()):
        raise ValueError("Which months are summer is not stated. Give summerMonths (Network > Line rating, field Summer months), such as [4, 5, 6, 7, 8, 9], or a rating for each month.")
    book.open_series(SHEET, ratings)
    try:
        parse_snapshot_labels(list(book.stamps(SHEET)))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Snapshot labels are not datetimes: {exc}") from exc
    entry, _changed = book.apply(FUNCTION, RATING, SHEET, "", static, parameters={"shares": shares, "summer_months": months, "compose": compose}, target=", ".join(ratings),
                                 source=SOURCE, mode=mode, **store.now())
    return {"lines": sorted(ratings), "summerMonths": months, "compose": compose, "snapshots": len(book.rows(SHEET) or []), "ids": [] if entry is None else [entry]}
