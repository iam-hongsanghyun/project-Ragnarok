from __future__ import annotations

from typing import Any

import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from ..pathway import PathwayConfig

number = use("utils.number")
parse_snapshot_labels = use("utils.parse_snapshot_labels")
UnclearDateError = use("utils.UnclearDateError")


def _snapshots_index(
    model: dict[str, list[dict[str, Any]]],
    pathway: PathwayConfig,
    notes: list[str] | None = None,
) -> pd.Index:
    """Build the snapshot index from the `snapshots` sheet, if present.

    Snapshot date strings are expected to already be ISO (the frontend
    normalizes input dates to ISO using the user's Date format setting before
    the model is sent here), so they parse unambiguously.

    The index is **sorted chronologically**: PyPSA steps through snapshots in
    index order and inter-temporal physics (storage state-of-charge, ramping,
    rolling horizon) are path-dependent, so a non-chronological sheet — e.g. a
    union of imported date ranges — would otherwise corrupt the solve and the
    time-axis of every chart. Reordering is reported via ``notes``.
    """
    rows = model.get("snapshots") or []
    labels: list[str] = []
    periods: list[int] = []
    for r in rows:
        for k in ("snapshot", "name", "datetime", "timestep", "index"):
            v = r.get(k)
            if v not in (None, ""):
                labels.append(str(v))
                break
        if pathway.enabled and pathway.snapshot_mapping_mode == "explicit_period_column":
            period_value = r.get("period")
            if period_value in (None, ""):
                periods.append(0)
            else:
                periods.append(int(number(period_value)))
    if not labels:
        return pd.Index([], dtype="object")
    if pathway.enabled and pathway.snapshot_mapping_mode == "explicit_period_column":
        try:
            timesteps = parse_snapshot_labels(labels)
        except UnclearDateError:
            raise
        except Exception:
            timesteps = pd.Index(labels, dtype="object")
        snapshots = pd.MultiIndex.from_arrays([periods, timesteps], names=["period", "timestep"])
        snapshots.name = "snapshot"
        ordered = snapshots.sort_values()
        if notes is not None and not ordered.equals(snapshots):
            notes.append(
                f"Snapshots were not in chronological order — reordered {len(ordered)} "
                "snapshots by (period, time) so storage/ramping dynamics are correct."
            )
        return ordered
    # Single-period run: dedupe labels so a pathway workbook (which lists the
    # same timestamp once per period via the `period` column) still produces
    # a unique snapshot index. Without this PyPSA's internal reindexing
    # raises "Reindexing only valid with uniquely valued Index objects".
    seen: set[str] = set()
    unique_labels: list[str] = []
    for label in labels:
        if label in seen:
            continue
        seen.add(label)
        unique_labels.append(label)
    try:
        idx = parse_snapshot_labels(unique_labels)
    except UnclearDateError:
        raise
    except Exception:
        # Non-datetime labels (e.g. "now" / integer steps) — keep input order.
        return pd.Index(unique_labels, dtype="object")
    ordered = idx.sort_values()
    if notes is not None and not ordered.equals(idx):
        notes.append(
            f"Snapshots were not in chronological order — reordered {len(ordered)} "
            "snapshots by time so storage/ramping dynamics and chart time-axes are correct."
        )
    return ordered


WEIGHTING_COLUMNS = ("objective", "stores", "generators")


def imported_weightings(
    model: dict[str, list[dict[str, Any]]],
    snapshots: pd.Index,
    notes: list[str] | None = None,
) -> pd.DataFrame | None:
    """Per-snapshot weightings carried by the ``snapshots`` sheet, or ``None``.

    PyPSA's ``snapshots.csv`` stores ``objective`` / ``stores`` / ``generators``
    columns (hours each snapshot represents). A 3-hourly network exported with
    weight 3 must keep it, or every energy and cost total is a third of the
    truth. Rows are matched to ``snapshots`` by label (first occurrence wins);
    in a pathway by period and label, and by label alone where the sheet has no
    row of that period (the snapshots are repeated for each period);
    blank/non-numeric cells and unmatched snapshots count as 1 h, which ``notes`` says. Returns
    ``None`` when the sheet carries no weighting column at all.
    """
    rows = model.get("snapshots") or []
    present = [c for c in WEIGHTING_COLUMNS if any(r.get(c) not in (None, "") for r in rows)]
    if not present or len(snapshots) == 0:
        return None
    labels: list[str] = []
    values: dict[str, list[float]] = {c: [] for c in present}
    for r in rows:
        label = next(
            (str(r[k]) for k in ("snapshot", "name", "datetime", "timestep", "index")
             if r.get(k) not in (None, "")),
            None,
        )
        if label is None:
            continue
        labels.append(label)
        for c in present:
            values[c].append(number(r.get(c), float("nan")))

    def filled(out: pd.DataFrame) -> pd.DataFrame:
        blank = {c: int(n) for c, n in out.isna().sum().items() if n}
        if blank and notes is not None:
            notes.append("Warning: snapshots sheet: no readable weight for "
                         + ", ".join(f"{n} snapshot(s) in '{c}'" for c, n in blank.items()) + "; each counts as 1 h.")
        return out.fillna(1.0)

    try:
        keys: pd.Index = parse_snapshot_labels(labels)
    except UnclearDateError:
        raise
    except Exception:
        keys = pd.Index(labels, dtype="object")
    frame = pd.DataFrame(values, index=keys)
    if "period" in (snapshots.names or []) and isinstance(snapshots, pd.MultiIndex):
        periods = [
            int(number(r.get("period"), 0)) for r in rows
            if any(r.get(k) not in (None, "") for k in ("snapshot", "name", "datetime", "timestep", "index"))
        ]
        by_label = frame[~frame.index.duplicated(keep="first")]
        frame.index = pd.MultiIndex.from_arrays([periods, keys], names=["period", "timestep"])
        frame = frame[~frame.index.duplicated(keep="first")]
        out = frame.reindex(snapshots).astype(float)
        # repeat_all_snapshots: the sheet has one row for the snapshot of every period.
        repeated = ~snapshots.isin(frame.index)
        out.loc[repeated] = by_label.reindex(snapshots.get_level_values(1)[repeated]).to_numpy(dtype=float)
        return filled(out)
    frame = frame[~frame.index.duplicated(keep="first")]
    return filled(frame.reindex(snapshots).astype(float))


def _apply_pathway_config(
    network: pypsa.Network,
    pathway: PathwayConfig,
    notes: list[str],
) -> None:
    if not pathway.enabled or not pathway.periods:
        return
    periods = [row.period for row in pathway.periods]
    network.set_investment_periods(periods)
    network.investment_period_weightings = network.investment_period_weightings.reindex(periods).fillna(1.0)
    for row in pathway.periods:
        network.investment_period_weightings.at[row.period, "objective"] = float(row.objective_weight)
        network.investment_period_weightings.at[row.period, "years"] = float(row.years_weight)
    notes.append(
        "Enabled pathway planning for periods "
        + ", ".join(str(period) for period in periods)
        + "."
    )
    if pathway.social_discount_rate is not None:
        notes.append(
            f"The objective weights of the periods come from the social discount rate of {pathway.social_discount_rate * 100:g} % a year, not from the typed ones: "
            + ", ".join(f"{row.period}: {row.objective_weight:.6g}" for row in pathway.periods) + "."
        )


def _normalize_dynamic_snapshot_index_names(network: pypsa.Network) -> None:
    for component in network.all_components:
        dynamic = network.c[component].dynamic
        for attr in dynamic:
            dynamic[attr].index.name = "snapshot"


def run_times(model: dict[str, Any], options: dict[str, Any]) -> pd.DatetimeIndex:
    """The snapshots of the run window, as dates."""
    labels = [str(r.get("snapshot")) for r in model.get("snapshots") or []]
    first = int(options.get("snapshotStart") or 0)
    last = int(options.get("snapshotEnd") or (first + int(options["snapshotCount"]) if options.get("snapshotCount") else len(labels)))
    return pd.DatetimeIndex(parse_snapshot_labels(labels))[first:last]
