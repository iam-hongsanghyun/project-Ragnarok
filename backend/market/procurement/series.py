"""``RAGNAROK_BuySeries`` on a changed time axis (a slice, a merge, a coarser resolution)."""
from __future__ import annotations

from typing import Any

import pandas as pd

from .resolve import PERIOD, axis
from .tables import INDEX, as_number, blank


def realign(rows: list[dict[str, Any]], new_labels: list[str], new_index: pd.Index, *, mode: str) -> list[dict[str, Any]]:
    """The series re-expressed on ``new_labels``.

    Args:
        mode: ``filter`` keeps the rows whose snapshot is still there; ``blocks``: each new snapshot takes the mean of the old ones it stands for. Rows that state an investment
            period stay apart by period, for a time may be there once in each.
    """
    rows = [r for r in rows if isinstance(r, dict) and not blank(r.get(INDEX))]
    old = axis([str(r[INDEX]) for r in rows])
    if not isinstance(old, pd.DatetimeIndex) or not isinstance(new_index, pd.DatetimeIndex) or len(new_index) != len(new_labels):
        return rows
    if any(not blank(r.get(PERIOD)) for r in rows):
        return _by_period(rows, new_labels, new_index, mode)
    names = list(dict.fromkeys(k for r in rows for k in r if k != INDEX))
    if mode == "filter":
        return [{INDEX: label, **{k: rows[i].get(k) for k in names}} for label, i in zip(new_labels, old.get_indexer(new_index), strict=True) if i >= 0]
    values = pd.DataFrame([[as_number(r.get(k)) for k in names] for r in rows], index=old, columns=names, dtype=float).sort_index()
    block = new_index.searchsorted(values.index, side="right") - 1
    means = values[block >= 0].groupby(block[block >= 0]).mean()
    return [{INDEX: new_labels[int(i)], **{k: None if pd.isna(v) else float(v) for k, v in row.items()}} for i, row in means.iterrows()]


def _by_period(rows: list[dict[str, Any]], new_labels: list[str], new_index: pd.Index, mode: str) -> list[dict[str, Any]]:
    """:func:`realign` for the rows of each investment period on their own."""
    first = ~new_index.duplicated()
    labels = [label for label, kept in zip(new_labels, first, strict=True) if kept]
    of = dict.fromkeys(as_number(r.get(PERIOD)) for r in rows)
    return [{INDEX: r[INDEX], PERIOD: p if p is None else int(p), **{k: v for k, v in r.items() if k != INDEX}}
            for p in of for r in realign([{k: v for k, v in r.items() if k != PERIOD} for r in rows if as_number(r.get(PERIOD)) == p], labels, new_index[first], mode=mode)]
