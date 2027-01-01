r"""Transforms of a time series on the log (:mod:`backend.app.log`): each is an entry of the part that owns the asset, computed from the original series.

``scale`` and ``set`` are the ``multiply`` and ``set`` of the log, as the Forge writes them. The others are kinds of their own, so a shift does not replace a clip.

Algorithm:
    $v_i$ is the value of snapshot $i = 0 \dots N-1$, blank where the series has none; a blank stays blank unless it says otherwise.

    $$ \text{offset: } v'_i = v_i + a \qquad \text{clip: } v'_i = \min(\max(v_i, l), h) \qquad \text{grow: } v'_i = v_i \left(1 + \frac{g}{100}\,\frac{i}{N-1}\right) $$

    $$ \text{shift, wrap: } v'_i = v_{(i-k) \bmod N} \qquad \text{shift: } v'_i = v_{i-k}, \text{ blanks and the open end take the nearest value before, else after} $$

    interpolate: a blank takes the value on the straight line between its neighbours, before the first and after the last value that value.

    ASCII: offset v+a; clip min(max(v,l),h); grow v*(1+g/100*i/(N-1)); shift v[(i-k) mod N], or v[i-k] with held ends; interpolate linear in i.

    Symbols: a offset, l and h bounds [unit of the series]; g growth from the first to the last snapshot [%]; k steps [1]; N number of snapshots [1].
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use
from backend.app.log.book import Book

kinds = use("log_app.kinds")
store = use("log_app.store")
tidy = use("log_app.tidy")
component_of = use("log_app.component_of")
owner_of = use("log_app.owner_of")

SOURCE = "Transform a series"
OFFSET, GROW, SHIFT, CLIP, INTERPOLATE = "offset", "grow_in_window", "shift", "clip", "interpolate"

#: Transform -> (kind in the log, field of the body with its amount). The last two have no amount.
OPS: dict[str, tuple[str, str | None]] = {
    "set": ("set", "value"), "scale": ("multiply", "factor"), "offset": (OFFSET, "delta"), "shift": (SHIFT, "shift"), "grow": (GROW, "growthPct"),
    "interpolate": (INTERPOLATE, None), "clip": (CLIP, None),
}


def _grow(values: np.ndarray, percent: float, _p: dict[str, Any]) -> np.ndarray:
    return values if len(values) < 2 else values * (1.0 + percent / 100.0 * np.arange(len(values)) / (len(values) - 1))


def _shift(values: np.ndarray, steps: float, p: dict[str, Any]) -> np.ndarray:
    if p["wrap"]:
        return np.roll(values, int(steps))
    return pd.Series(values).shift(int(steps)).ffill().bfill().to_numpy(dtype=float)


def _clip(values: np.ndarray, _amount: float, p: dict[str, Any]) -> np.ndarray:
    low, high = p["min"], p["max"]
    return np.clip(values, -np.inf if low is None else low, np.inf if high is None else high)


def _interpolate(values: np.ndarray, _amount: float, _p: dict[str, Any]) -> np.ndarray:
    known = np.flatnonzero(~np.isnan(values))
    return np.interp(np.arange(len(values)), known, values[known]) if known.size else values


def _clip_words(p: dict[str, Any]) -> str:
    said = [f"{word} {p[key]:.10g}" for word, key in (("not below", "min"), ("not above", "max")) if p[key] is not None]
    return " and ".join(said) or "without bounds"


kinds.register(OFFSET, lambda v, a, _p: v + a, lambda p: f"{p['amount']:+.10g} at each snapshot")
kinds.register(GROW, _grow, lambda p: f"{p['amount']:+.10g} % from the first to the last snapshot")
kinds.register(SHIFT, _shift, lambda p: f"moved by {p['amount']:+d} snapshots, {'round the end' if p['wrap'] else 'ends held'}", blanks=True)
kinds.register(CLIP, _clip, _clip_words)
kinds.register(INTERPOLATE, _interpolate, lambda _p: "blanks filled on a straight line")


def transform(book: Book, sheet: str, op: str, body: dict[str, Any], columns: list[str] | None, mode: str) -> dict[str, Any]:
    """Write one transform of a series sheet, one entry for each part that owns some of the assets.

    Args:
        op: a name of :data:`OPS`.
        body: the fields of the request, which hold the amounts.
        columns: only these assets, which the sheet has to have. ``None`` or empty: all.
        mode: ``replace`` takes the place of an earlier entry of the same kind on an asset, ``add`` acts on top of it.

    Raises:
        ValueError: a column that is not in the sheet, or bounds that no value fits.
    """
    if unknown := [c for c in columns or () if c == "period" or c not in book.names(sheet)]:
        raise ValueError(f"{sheet} has no column {', '.join(map(repr, unknown))}.")
    if op == "clip":
        low, high = body["minValue"], body["maxValue"]
        if low is None and high is None:
            raise ValueError("Clip needs a lower bound (minValue), an upper bound (maxValue), or both.")
        if low is not None and high is not None and low > high:
            raise ValueError(f"Clip: the lower bound {low:g} is above the upper bound {high:g}.")
    kind, field = OPS[op]
    amount = 0.0 if field is None else float(body[field])
    parameters: dict[str, Any] = {"series": True}
    if field is not None:
        parameters["amount"] = int(amount) if op == "shift" else tidy(amount)
    if op == "shift":
        parameters["wrap"] = bool(body["wrap"])
    if op == "clip":
        parameters |= {"min": body["minValue"], "max": body["maxValue"]}
    wanted = set(columns or ())
    names = [n for n in book.names(sheet) if n != "period" and (not wanted or n in wanted)]
    component = component_of(sheet)
    # The assets of a sheet such as RAGNAROK_FuelPrices are its own columns; they have no row.
    places, rows = ({}, []) if component == sheet else (book.names(component), book.rows(component) or [])
    owner, by_part = owner_of(book.rows), {}
    for name in names:
        by_part.setdefault(owner(sheet, rows[places[name]] if name in places else {}), []).append(name)
    ids = []
    for part, assets in by_part.items():
        target = ", ".join(assets) if wanted else component
        entry, _changed = book.apply(part, kind, sheet, "", dict.fromkeys(assets, amount), parameters=parameters, target=target, source=SOURCE, mode=mode, **store.now())
        ids += [] if entry is None else [entry]
    after = book.rows(sheet) or []
    return {"name": sheet, "kind": "series", "total": len(after), "columns": list(dict.fromkeys(c for r in after for c in r)), "ids": ids}
