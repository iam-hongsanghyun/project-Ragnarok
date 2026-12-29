"""What the user states about reading series, comparing runs, plugins and fixed costs is used, and what is replaced is said."""
from __future__ import annotations

import io
import zipfile

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.project_settings import limits
from backend.app.retirement import fixed_cost
from backend.app.session import timeseries
from backend.file.files.pypsa_io import pypsa_io
from backend.plugins import frontend_plugins, plugins
from backend.results.results.analytics.comparison import comparison
from backend.results.results.analytics.pivot import pivot


def test_an_unknown_aggregation_is_refused_and_names_the_known_ones() -> None:
    frame = pd.DataFrame({"snapshot": ["a", "b"], "g": [1.0, 3.0]})
    with pytest.raises(ValueError, match=r"'sum' is not known.*mean, point, max, min"):
        timeseries.slice_and_reduce(frame, start=0, end=None, max_points=1, agg="sum", index_col="snapshot")
    assert timeseries.slice_and_reduce(frame, start=0, end=None, max_points=1, agg="max", index_col="snapshot")["rows"][0]["g"] == 3.0


@pytest.mark.parametrize(("points", "kept", "stride"), [(600, 500, 2), (0, 1000, 1), (100, 100, 10)])
def test_a_comparison_has_as_many_points_as_asked(points: int, kept: int, stride: int) -> None:
    analytics = {"result": {"dispatchSeries": [{"label": str(i)} for i in range(1000)]}}
    entry = comparison.run_comparison_entry("r", analytics, ["generation-time"], points)
    assert (len(entry["dispatchSeries"]), entry["dispatchStride"]) == (kept, stride)


def test_pivot_can_leave_values_out() -> None:
    assert {"not in", "!="} <= set(pivot.FILTER_OPS)
    assert pivot._COMPARE["!="](1.0, 2.0) and not pivot._COMPARE["!="](2.0, 2.0)


def _package(size: int) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("module.json", '{"id": "x"}')
        z.writestr("index.js", "a" * size)
    return out.getvalue()


def test_the_users_unzipped_size_replaces_the_servers_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugins, "MAX_PLUGIN_UNZIPPED_BYTES", 1024)
    monkeypatch.setattr(limits, "of_request", lambda key: None)
    with pytest.raises(HTTPException, match="limitUnzippedMb"):
        frontend_plugins.parse_package(_package(5000))
    monkeypatch.setattr(limits, "of_request", lambda key: 1)
    assert frontend_plugins.parse_package(_package(5000))["id"] == "x"


def test_the_fixed_cost_of_the_old_column_is_named_where_the_new_one_is_zero() -> None:
    rows = {"generators": [{"name": "a", "fom_cost": 0, "retirement_fixed_cost": 5000}, {"name": "b", "retirement_fixed_cost": 3}, {"name": "c", "fom_cost": 0}]}
    note = fixed_cost.replaced_note(rows, ("generators",)) or ""
    assert "a (5000)" in note and "b (" not in note and note.startswith("1 unit(s)")
    assert fixed_cost.replaced_note({"generators": rows["generators"][1:]}, ("generators",)) is None


def test_renamed_pandapower_rows_are_counted() -> None:
    table = {"columns": ["index", "name", "p_mw"], "data": [[0, None, 1.0], [1, "a", 2.0], [2, "a", 3.0], [3, "b", 4.0]]}
    net = pypsa_io._net_from_dump({"f_hz": 50, "tables": {"load": table}})
    assert net.renamed == {"load": 3} and list(net.load["name"]) == ["load 0", "load 1", "load 2", "b"]
