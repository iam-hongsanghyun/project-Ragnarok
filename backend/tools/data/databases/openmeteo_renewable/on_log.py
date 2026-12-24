r"""Weather profiles and hydro inflow on the log (:mod:`backend.app.log`): the series that was fetched is kept with the entry, and the original below it.

One attachment is one entry in the log of each part that owns some of the assets: renewables for wind and solar, storage for hydro. Attached again it takes
the place of the earlier one; taken out, the values and the snapshots of before are back (:mod:`.axis`).

Algorithm:
    $$ v'_{a,t} = g_{a,t} \;\text{ where } g \text{ has a value, else } v_{a,t}, \text{ else } b $$
    ASCII: new = given where it has a value, else the original, else the fill (1 for p_max_pu, blank for inflow).

    v: original value of asset a at snapshot t; g: given series; p_max_pu [1], inflow [MW]; b: fill.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from backend.app.hook_registry.table import use
from backend.app.log import kinds
from backend.app.log.book import Book, Entry

from . import axis

store = use("log_app.store")
SNAPSHOTS = use("log_app.SNAPSHOTS")
component_of = use("log_app.component_of")
owner_of = use("log_app.owner_of")

WEATHER, INFLOW = "weather_profile", "hydro_inflow"
SHEET = {WEATHER: "generators-p_max_pu", INFLOW: "storage_units-inflow"}
SOURCE = {WEATHER: "Weather profiles", INFLOW: "Hydro inflow"}
TARGET = {WEATHER: "wind and solar", INFLOW: "hydro storage"}


def _effect(fill: float | None) -> kinds.Effect:
    def effect(values: np.ndarray, _amount: float, p: dict[str, Any]) -> np.ndarray:
        out = np.where(np.isnan(p["given"]), values, p["given"]) if "given" in p else values
        return out if fill is None else np.where(np.isnan(out), fill, out)

    return effect


def _undo(book: Book, entry: Entry) -> None:
    added = axis.lift(book, entry, *axis.active(book))
    if added is not None:
        axis.arrange(book, added)


kinds.register(WEATHER, _effect(axis.FILL[SHEET[WEATHER]]), lambda p: f"= weather of {p['from']} to {p['to']} ({p['source']}), performance ratio {p['performance_ratio']:g}", undo=_undo)
kinds.register(INFLOW, _effect(axis.FILL[SHEET[INFLOW]]), lambda p: f"= river discharge of {p['from']} to {p['to']}, mean {p['target_capacity_factor']:g} of p_nom", undo=_undo)


def attach(book: Book, kind: str, rows: list[dict[str, Any]], assets: list[str], parameters: dict[str, Any], snapshots: str) -> dict[str, Any]:
    """Write the fetched series of ``assets`` in place of those attached before.

    Args:
        kind: :data:`WEATHER` or :data:`INFLOW`.
        rows: ``{"snapshot": label, asset: value}``.
        parameters: what the user entered.
        snapshots: :data:`.axis.UNION` or :data:`.axis.WINDOW`.

    Returns:
        ``{"rows": the whole sheet, "ids": the numbers of the entries}``.
    """
    sheet, labels = SHEET[kind], [str(r["snapshot"]) for r in rows]
    added = axis.lift(book, *axis.active(book)) or {}
    book.settle(sheet, "")
    created = not book.rows(sheet)
    added[SNAPSHOTS] = added.get(SNAPSHOTS, set()) | axis.add(book, SNAPSHOTS, labels)
    if not created:
        more = axis.add(book, sheet, [*labels, *(book.stamps(SNAPSHOTS) if snapshots == axis.UNION else [])])
        added[sheet] = added.get(sheet, set()) | more
    book.open_series(sheet, assets)
    if created:
        added[sheet] = set(axis.keys(book, sheet))
    found = {axis.key(r["snapshot"]): r for r in rows}
    places = [found.get(k, {}) for k in axis.keys(book, sheet)]
    owner, component = owner_of(book.rows), component_of(sheet)
    at = book.names(component)
    by_part: dict[str, list[str]] = {}
    for name in assets:
        by_part.setdefault(owner(sheet, (book.rows(component) or [])[at[name]] if name in at else {}), []).append(name)
    ids: list[int] = []
    for part, names in by_part.items():
        entry, _changed = book.apply(
            part, kind, sheet, "", dict.fromkeys(names, 1.0), parameters={**parameters, "snapshots": snapshots, **({"with": ids[0]} if ids else {})}, target=TARGET[kind],
            source=SOURCE[kind], given={n: [r.get(n) for r in places] for n in names}, always=True, **store.now())
        ids += [] if entry is None else [entry]
    axis.arrange(book, added)
    return {"rows": book.rows(sheet) or [], "ids": ids}
