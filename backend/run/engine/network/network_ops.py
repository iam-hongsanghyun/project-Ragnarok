"""What every operation on a whole network needs: the network from the workbook as it stands, and back to a workbook.

An operation takes the workbook model (as ``build_network`` does) and returns a *reduced workbook model* via ``network_to_model``, so the
session can swap it in. The operations are in ``model/time/temporal_cluster.py``, ``component/network/reduction/slice_model.py``,
``model/build/merge_models.py`` and ``model/check/network_analysis.py``.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import build_components
from .serialize import carry_own_columns, network_to_model, preserved_config_sheets

engine_hooks = use("hook_registry.engine_hooks")


def build_plain(model: dict[str, list[dict[str, Any]]], scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> pypsa.Network:
    """Build the network the way structural transforms do: 1:1, whole time axis, no run-time steps."""
    network, _ = build_components(dict(model), options)
    return network


def to_workbook(
    network: pypsa.Network, source: dict[str, list[dict[str, Any]]], *, time_axis: str = "same"
) -> dict[str, list[dict[str, Any]]]:
    """Serialise back to a workbook and carry the Ragnarok config sheets across.

    ``time_axis`` says how the snapshots changed, so a module's own temporal sheet stays aligned: ``same`` (structural
    transform), ``filter`` (a slice / merge keeps a subset of the labels) or ``blocks`` (a temporal reduction).
    """
    reduced = network_to_model(network)
    for sheet, rows in preserved_config_sheets(source).items():
        reduced.setdefault(sheet, rows)
    carry_own_columns(reduced, source)
    if time_axis != "same" and isinstance(network.snapshots, pd.DatetimeIndex):
        labels = [str(r.get("snapshot", "")) for r in reduced.get("snapshots", [])]
        engine_hooks.realign_time_axis(reduced, labels, network.snapshots, time_axis)
    return reduced


def counts(network: pypsa.Network) -> dict[str, Any]:
    weights = network.snapshot_weightings["objective"]
    return {
        "snapshots": int(len(network.snapshots)),
        "buses": int(len(network.buses)),
        "weightedHours": float(weights.sum()),
    }
