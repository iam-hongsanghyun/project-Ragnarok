r"""Fixed plus variable capacity inside a solve: the one place of this expression (custom constraints, native rows, siting totals, capacity market).

Algorithm:
    $$ C = \sum_{i \in F} w_i\,\bar P_i + \sum_{i \in V} w_i\,P_i $$
    ASCII: C = sum over F of w[i] * p_nom[i] + sum over V of w[i] * P[i]

    :math:`F` / :math:`V`: assets of a fixed size / whose size the run chooses; :math:`\bar P_i`: ``p_nom`` (MW); :math:`P_i`: the variable (MW); :math:`w_i`: what a MW counts (1
    where nothing is stated). Capacity is a stock, so there is no weight of a snapshot.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

import pandas as pd
import xarray as xr


def extendable(static: pd.DataFrame, names: Sequence[str]) -> list[str]:
    """Those of ``names`` whose size the run chooses."""
    return [g for g in names if "p_nom_extendable" in static.columns and bool(static.at[g, "p_nom_extendable"])]


def stated_mw(static: pd.DataFrame, names: Sequence[str], per_mw: Mapping[str, float] | None = None, *, blank_is_zero: bool = True) -> float:
    """Sum of ``p_nom``. ``blank_is_zero`` = false: a size that is not known makes the sum unknown (NaN) too."""
    sizes = static.loc[list(names), "p_nom"].astype(float)
    if per_mw is not None:
        sizes = sizes * [per_mw[g] for g in names]
    return float(sizes.fillna(0.0).sum() if blank_is_zero else sizes.sum(skipna=False))


def fixed_mw(static: pd.DataFrame, names: Sequence[str]) -> float:
    """The fixed part of ``names``; what the run sizes counts nothing."""
    sized = set(extendable(static, names))
    return stated_mw(static, [g for g in names if g not in sized])


def split_mw(static: pd.DataFrame, names: Sequence[str], size: Any | None, *, sized: Collection[str] | None = None, per_mw: Mapping[str, float] | None = None,
             blank_is_zero: bool = True) -> tuple[float, Any | None]:
    """``(fixed MW, variable MW)`` of assets of one component.

    Args:
        static: The component's table.
        names: The assets.
        size: Its size variable (``<Component>-p_nom`` of the model). ``None``: the run sizes nothing, and every asset counts with its ``p_nom``.
        sized: The assets whose size the run chooses; ``None``: ``p_nom_extendable`` says so.
        per_mw: What a MW of each asset counts; ``None``: 1.
        blank_is_zero: See :func:`stated_mw`.

    Returns:
        The variable part is a linopy expression, or ``None`` where no asset has a variable.
    """
    chosen = set(extendable(static, names) if sized is None else sized) if size is not None else set()
    free = [g for g in names if g in chosen]
    fixed = stated_mw(static, [g for g in names if g not in chosen], per_mw, blank_is_zero=blank_is_zero)
    if not free:
        return fixed, None
    dim = size.dims[0]
    own = size.sel({dim: free})
    return fixed, (own if per_mw is None else own * xr.DataArray([per_mw[g] for g in free], dims=[dim], coords={dim: free})).sum()


def total_mw(static: pd.DataFrame, names: Sequence[str], size: Any | None) -> Any:
    """Fixed plus variable MW: a linopy expression, or a plain ``float`` where nothing is sized. A float has no decision variable, so no constraint can bind it."""
    fixed, variable = split_mw(static, names, size)
    return fixed if variable is None else fixed + variable
