"""A workbook stores 100.0 as the whole number 100: such a series must cluster like any other."""
from __future__ import annotations

import pandas as pd
import pytest

from backend.model.time.temporal_cluster import temporal_cluster


def test_a_series_of_whole_numbers_is_averaged_over_a_block() -> None:
    """Blocks of 3 h over 100, 100, 200 and 200, 200, 200 MW: 400/3 and 200 MW, and the energy stays 1,000 MWh."""
    stamps = [t.isoformat() for t in pd.date_range("2030-01-01", periods=6, freq="h")]
    out = temporal_cluster({
        "snapshots": [{"snapshot": t} for t in stamps],
        "buses": [{"name": "b"}],
        "loads": [{"name": "L", "bus": "b"}],
        "loads-p_set": [{"snapshot": t, "L": v} for t, v in zip(stamps, [100, 100, 200, 200, 200, 200])],
    }, method="resample", offset="3h")
    load = [row["L"] for row in out["model"]["loads-p_set"]]
    assert load == pytest.approx([400 / 3, 200.0]) and 3 * sum(load) == pytest.approx(1000.0)
