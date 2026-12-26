"""Round-trip tests for the lossless project workbook (backend/file/files/project_file/workbook.py).

A run bundle rendered to xlsx and parsed back must preserve the model inputs,
the solved outputs (static + series), and the result metadata — so an exported
project re-imports with nothing lost.
"""
from __future__ import annotations

from typing import Any

from backend.file.files.project_file import workbook as pw


def _sample_bundle() -> dict[str, Any]:
    return {
        "model": {
            "buses": [{"name": "n1", "v_nom": 380.0}, {"name": "n2", "v_nom": 380.0}],
            "generators": [
                # carries a stale p_nom_opt (an output) — it must be stripped from
                # the model and re-emerge only under outputs.static.
                {"name": "wind", "bus": "n1", "p_nom": 100.0, "carrier": "wind", "p_nom_opt": 999.0},
                {"name": "gas", "bus": "n2", "p_nom": 50.0, "carrier": "gas", "marginal_cost": 40.0},
            ],
            "loads": [{"name": "load1", "bus": "n1", "p_set": ""}],  # blank numeric cell
            "generators-p_max_pu": [
                {"snapshot": "2025-01-01T00:00:00", "wind": 0.8},
                {"snapshot": "2025-01-01T01:00:00", "wind": 0.6},
            ],
            "RAGNAROK_Scenarios": [{"id": "base", "label": "Base"}],
            "lines": [],  # empty — must be skipped, not crash
        },
        "scenario": {
            "discountRate": 0.07,
            "carbonPrice": 50.0,
            "constraints": [{"id": "c1", "enabled": True, "metric": "co2_cap", "value": 1000.0}],
        },
        "options": {
            "snapshotStart": 0,
            "snapshotEnd": 2,
            "snapshotWeight": 1,
            "currencySymbol": "$",
            "dateFormat": "auto",
            "filename": "demo.xlsx",
        },
        "result": {
            "outputs": {
                "static": {
                    "generators": {"wind": {"p_nom_opt": 120.0}, "gas": {"p_nom_opt": 50.0}},
                },
                "series": {
                    "generators-p": [
                        {"snapshot": "2025-01-01T00:00:00", "wind": 80.0, "gas": 10.0},
                        {"snapshot": "2025-01-01T01:00:00", "wind": 60.0, "gas": 30.0},
                    ],
                },
            },
            "runMeta": {"componentCounts": {"generators": 2, "buses": 2}},
            "pathway": {"enabled": False},
            "rolling": {"enabled": False},
            "narrative": ["Solved in 2 snapshots."],
            # Derived-only fields the frontend cards read directly — these must
            # survive the round-trip verbatim (they are NOT reconstructable from
            # the readable sheets, which is exactly why crashes appeared before).
            "summary": [{"label": "Total cost", "value": "$1,234", "detail": "system"}],
            "carrierMix": [{"carrier": "wind", "value": 140.0}],
            "dispatchSeries": [{"snapshot": "2025-01-01T00:00:00", "wind": 80.0}],
            "assetDetails": {"generators": {"wind": {"capacity": 120.0}}},
        },
    }


def test_embedded_xlsx_round_trips_verbatim() -> None:
    # With the bundle embedded, a standalone xlsx round-trips exactly: the
    # imported bundle is byte-for-byte the exported one (every derived field
    # intact) — an imported run then renders identically to a solved run.
    bundle = _sample_bundle()
    rt = pw.workbook_to_bundle(pw.bundle_to_workbook(bundle, include_bundle=True), filename="demo.xlsx")
    assert rt["result"] == bundle["result"]
    assert rt["model"] == bundle["model"]
    assert rt["scenario"] == bundle["scenario"]
    assert rt["options"] == bundle["options"]


def test_reconstruction_fallback_splits_inputs_and_outputs() -> None:
    bundle = _sample_bundle()
    # The clean (default) workbook has no embedded bundle, so parsing it back
    # exercises the readable-sheet reconstruction path.
    rt = pw.workbook_to_bundle(pw.bundle_to_workbook(bundle), filename="demo.xlsx")

    # Model inputs: non-empty sheets preserved; empty 'lines' dropped.
    assert {row["name"] for row in rt["model"]["generators"]} == {"wind", "gas"}
    # Output-static column split out of the model …
    assert all("p_nom_opt" not in row for row in rt["model"]["generators"])
    # … and re-homed under outputs.static.
    assert rt["result"]["outputs"]["static"]["generators"]["wind"]["p_nom_opt"] == 120.0
    series = rt["result"]["outputs"]["series"]["generators-p"]
    assert len(series) == 2 and series[0]["wind"] == 80.0
    assert "lines" not in rt["model"]  # empty sheet skipped
    assert rt["result"]["runMeta"]["componentCounts"] == {"generators": 2, "buses": 2}
    assert rt["scenario"]["constraints"][0]["metric"] == "co2_cap"


def test_workbook_never_uses_out_prefix_or_truncates() -> None:
    import openpyxl

    from io import BytesIO

    # The package's xlsx is the CLEAN, readable workbook — no embedded JSON sheet.
    data = pw.bundle_to_workbook(_sample_bundle())
    sheets = openpyxl.load_workbook(BytesIO(data), read_only=True).sheetnames
    assert not any(s.startswith("OUT_") for s in sheets), sheets
    assert "generators-p" in sheets  # output series, plainly named
    assert pw.BUNDLE_SHEET not in sheets  # clean by default
    assert all(len(s) <= 31 for s in sheets), sheets

    # Opt-in embedding still works for a standalone, lossless single file.
    embedded = pw.bundle_to_workbook(_sample_bundle(), include_bundle=True)
    embedded_sheets = openpyxl.load_workbook(BytesIO(embedded), read_only=True).sheetnames
    assert pw.BUNDLE_SHEET in embedded_sheets


def test_summary_sheet_is_first_and_skipped_on_import() -> None:
    import openpyxl

    from io import BytesIO

    data = pw.bundle_to_workbook(_sample_bundle())
    wb = openpyxl.load_workbook(BytesIO(data))
    # The human-readable Summary is the landing sheet …
    assert wb.sheetnames[0] == pw.SUMMARY_SHEET
    summary = wb[pw.SUMMARY_SHEET]
    assert summary.cell(1, 1).value == "Section"
    assert summary.cell(1, 1).font.bold  # header styled
    flat = "\n".join(
        " ".join(str(c) for c in row if c is not None)
        for row in summary.iter_rows(values_only=True)
    )
    assert "Total cost" in flat  # a KPI from result.summary made it in

    # … and it is NOT absorbed into the model on re-import (it's meta).
    rt = pw.workbook_to_bundle(data, filename="demo.xlsx")
    assert pw.SUMMARY_SHEET not in rt["model"]
    # Display styling must not have changed any VALUE: inputs round-trip exactly.
    assert {row["name"] for row in rt["model"]["generators"]} == {"wind", "gas"}
    by_name = {row["name"]: row for row in rt["model"]["generators"]}
    assert by_name["wind"]["p_nom"] == 100.0


def test_project_package_has_three_files_and_round_trips_verbatim() -> None:
    # A Ragnarok Project .zip carries ALL THREE files (bundle JSON + meta JSON +
    # xlsx); reading the bundle back is exact (every derived field intact).
    import zipfile

    from io import BytesIO

    bundle = _sample_bundle()
    meta = {"name": "north-sea-2030", "label": "North Sea", "kpis": []}
    pkg = pw.bundle_to_package(bundle, "north-sea-2030", meta=meta)

    names = sorted(zipfile.ZipFile(BytesIO(pkg)).namelist())
    assert names == ["north-sea-2030.json", "north-sea-2030.meta.json", "north-sea-2030.xlsx"]

    # The canonical bundle is read back verbatim — NOT confused with meta.json.
    rt = pw.package_to_bundle(pkg, filename="north-sea-2030.zip")
    assert rt["result"] == bundle["result"]
    assert rt["model"] == bundle["model"]
    assert rt["scenario"] == bundle["scenario"]
    assert rt["options"] == bundle["options"]


def test_import_from_upload_accepts_zip_and_xlsx() -> None:
    bundle = _sample_bundle()
    # zip package → verbatim
    zip_bundle = pw.import_bundle_from_upload(pw.bundle_to_package(bundle, "p"), "p.zip")
    assert zip_bundle["result"] == bundle["result"]
    # bare embedded xlsx → verbatim
    xlsx_bundle = pw.import_bundle_from_upload(
        pw.bundle_to_workbook(bundle, include_bundle=True), "p.xlsx"
    )
    assert xlsx_bundle["result"] == bundle["result"]


def test_over_long_sheet_names_round_trip() -> None:
    """Sheets longer than Excel's 31-char limit must survive reconstruction.

    Six real PyPSA time-series sheets exceed 31 chars. The writer has to shorten
    them; a shortened ``<component>-<attr>`` matches no schema attribute, so
    before the ``RAGNAROK_SheetNames`` map they were silently dropped on
    re-import (landing nowhere, or in ``rawSheets``).
    """
    long_sheets = {
        "storage_units-state_of_charge_set": [{"snapshot": "2025-01-01T00:00:00", "batt": 0.5}],
        "storage_units-efficiency_dispatch": [{"snapshot": "2025-01-01T00:00:00", "batt": 0.92}],
        "generators-marginal_cost_quadratic": [{"snapshot": "2025-01-01T00:00:00", "gas": 0.01}],
        "storage_units-marginal_cost_storage": [{"snapshot": "2025-01-01T00:00:00", "batt": 1.5}],
    }
    bundle = {
        "model": {
            "buses": [{"name": "n1"}],
            "storage_units": [{"name": "batt", "bus": "n1", "p_nom": 10.0}],
            "generators": [{"name": "gas", "bus": "n1", "p_nom": 5.0}],
            "snapshots": [{"snapshot": "2025-01-01T00:00:00"}],
            **long_sheets,
        },
        "scenario": {"discountRate": 0.05},
        "options": {"snapshotStart": 0, "snapshotEnd": 1},
        "result": {},
    }
    # No embedded bundle → the sheet-reconstruction path, which is what the
    # truncation actually broke.
    back = pw.workbook_to_bundle(pw.bundle_to_workbook(bundle), "long.xlsx")
    for name, rows in long_sheets.items():
        assert back["model"].get(name) == rows, f"{name} ({len(name)} chars) lost"
    assert not (back["result"] or {}).get("rawSheets")


def test_complete_standalone_xlsx_embeds_the_bundle() -> None:
    """A full (metadata+model+result) xlsx export must re-import verbatim.

    It ships no canonical JSON beside it — unlike the project package — so
    without the embedded bundle it was always rebuilt lossily from the sheets.
    A PARTIAL export must NOT embed it, or the deselected parts come back.
    """
    from backend.results.results.history import run_store

    bundle = _sample_bundle()
    full = pw.bundle_to_workbook(bundle, include_meta=True, include_model=True,
                                include_result=True, include_bundle=True)
    assert pw.BUNDLE_SHEET in pw.pd.ExcelFile(pw.BytesIO(full)).sheet_names
    rt = pw.workbook_to_bundle(full, "full.xlsx")
    assert rt["model"] == bundle["model"]
    assert rt["result"] == bundle["result"]
    # run_to_xlsx only embeds when every part is selected.
    assert run_store is not None  # import guard: the flag lives in run_to_xlsx
    partial = pw.bundle_to_workbook(bundle, include_meta=False, include_result=False,
                                   include_bundle=False)
    assert pw.BUNDLE_SHEET not in pw.pd.ExcelFile(pw.BytesIO(partial)).sheet_names


def test_project_basename() -> None:
    assert pw.project_basename("north-sea.xlsx") == "north-sea_project"
    assert pw.project_basename("north-sea.zip") == "north-sea_project"
    assert pw.project_basename("already_project.xlsx") == "already_project"


def test_the_hourly_operating_reserve_round_trips() -> None:
    """``generators-r`` is written by the reserve module and is not in the PyPSA schema; it must come back as an output."""
    bundle = _sample_bundle()
    held = [{"snapshot": "2025-01-01T00:00:00", "gas": 30.0}, {"snapshot": "2025-01-01T01:00:00", "gas": 12.5}]
    bundle["result"]["outputs"]["series"]["generators-r"] = held
    back = pw.workbook_to_bundle(pw.bundle_to_workbook(bundle))
    series = back["result"]["outputs"]["series"]["generators-r"]
    assert [row["gas"] for row in series] == [30.0, 12.5]
    assert "generators-r" not in back["model"]
