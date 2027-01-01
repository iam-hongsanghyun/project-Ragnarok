"""Merge another network into the model with ``n.merge(other)`` of PyPSA (P39)."""
from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa
from fastapi import HTTPException

from backend.app.hook_registry.table import use
carry_own_columns = use("network_engine.carry_own_columns")
build_plain = use("network_engine.build_plain")
counts = use("network_engine.counts")
to_workbook = use("network_engine.to_workbook")


#: How a carrier is shown; a difference in it is no difference between two models.
_LOOKS = ("color", "nice_name")


def _leave_shared_carriers(base: Any, extra: Any) -> None:
    """Drop from ``extra`` the carriers that ``base`` has too: a carrier is a kind of energy, so the same name is the same one in both.

    Raises:
        HTTPException: 400 when the two state different values for it, as the merged model can hold only one.
    """
    mine, theirs = base.carriers, extra.carriers
    shared = mine.index.intersection(theirs.index)
    columns = [c for c in theirs.columns.intersection(mine.columns) if c not in _LOOKS]
    differ = [f"{name}: {c} {mine.at[name, c]} here and {theirs.at[name, c]} in the other model"
              for name in shared for c in columns if mine.at[name, c] != theirs.at[name, c] and not (pd.isna(mine.at[name, c]) and pd.isna(theirs.at[name, c]))]
    if differ:
        raise HTTPException(status_code=400, detail=f"The two models state different values for the same carrier ({'; '.join(differ)}). Make them equal in the carriers sheet, "
                                                    "or skip Carrier in the merge (componentsToSkip) to keep the values of this model.")
    extra.remove("Carrier", shared)


def _refuse_clashes(base: pypsa.Network, extra: pypsa.Network, skipped: list[str]) -> None:
    """Refuse a component class to skip that does not exist, and name the components that both models have."""
    known = {c.name: c for c in extra.components}
    if unknown := [c for c in skipped if c not in known]:
        raise HTTPException(status_code=400, detail=f"componentsToSkip has no component {', '.join(map(repr, unknown))}; it takes {', '.join(sorted(known))}.")
    both = {
        name: sorted(map(str, c.static.index.intersection(base.components[name].static.index)))
        for name, c in known.items() if name not in (*skipped, "Carrier", "LineType", "TransformerType", "SubNetwork")
    }
    if both := {name: shared for name, shared in both.items() if shared}:
        said = "; ".join(f"{name} {', '.join(shared)}" for name, shared in both.items())
        raise HTTPException(status_code=400, detail=f"Both models have: {said}. Rename them in one of the models, or skip the component in the merge (componentsToSkip).")


def merge_models(
    model: dict[str, list[dict[str, Any]]],
    other: dict[str, list[dict[str, Any]]],
    *,
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    components_to_skip: list[str] | None = None,
    with_time: bool = True,
) -> dict[str, Any]:
    """Merge ``other`` into ``model`` (``n.merge``): union of components, names must be unique but for carriers, which the models may share.

    Raises:
        HTTPException: 400 when component names collide, a shared carrier has two values, or the merge fails.
    """
    base = build_plain(model, scenario, options)
    extra = build_plain(other, scenario, options)
    before = counts(base)
    _refuse_clashes(base, extra, components_to_skip or [])
    if "Carrier" not in (components_to_skip or []):
        _leave_shared_carriers(base, extra)
    try:
        merged = base.merge(extra, components_to_skip=components_to_skip, inplace=False, with_time=with_time)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"merge failed: {exc}") from exc
    joined = to_workbook(merged, model, time_axis="filter")
    carry_own_columns(joined, other)
    return {
        "model": joined,
        "before": before,
        "after": counts(merged),
        "merged": counts(extra),
    }
