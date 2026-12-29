"""The project template: every input sheet a person fills in, with its columns and without values.

Fill the sheets with your own data and settings (Excel, or a script / agent writing the same sheets), open the file
in Ragnarok (Import Project) and press Run: the settings in ``RAGNAROK_RunSettings`` and the limits in
``RAGNAROK_PeriodBudgets`` are what the run uses. The format is ``docs/project-file.md``.
"""
from __future__ import annotations

import io
from typing import Any

import pandas as pd

from backend.app.hook_registry.table import use

run_settings = use("scenarios.run_settings")

README_SHEET = "README"

_README = [
    ("What this is", "A Ragnarok project template: the input sheets with their columns, empty. Enter your own data and settings; add any other PyPSA attribute as a column."),
    ("How to use", "Fill the sheets, then in Ragnarok: Model -> Import Project -> pick this file -> Run."),
    ("snapshots", "One row per time step: snapshot (date-time) and the hours it stands for in objective / generators / stores (6 for 6-hourly)."),
    ("Component sheets", "buses, carriers, generators, loads, lines, links, storage_units, stores: one row per component, columns = PyPSA attributes in PyPSA units (MW, MWh, currency/MWh, t/MWh)."),
    ("Time series", "<component>-<attribute> (generators-p_max_pu, loads-p_set): one row per snapshot, one column per component name."),
    ("RAGNAROK_RunSettings", "How the run is solved: window, carbon price, discount rate, load shedding, rolling horizon, solver, currency, modules. Blank value = the default of the project Settings."),
    ("RAGNAROK_PeriodBudgets", "Energy or emission limits over a period (YYYY-MM, YYYY or start/end): kept exactly in a single solve, carried over window by window in a rolling run."),
    ("RAGNAROK_Schema", "Leave as is: it says the costs follow PyPSA's semantics."),
    ("Reference", "docs/project-file.md in the Ragnarok repository; MCP: describe_project_file."),
]


#: The input sheets with their columns. Every cell is the user's: the template states no value.
SHEETS: dict[str, tuple[str, ...]] = {
    "snapshots": ("snapshot", "objective", "generators", "stores"),
    "buses": ("name", "carrier", "v_nom", "x", "y"),
    "carriers": ("name", "co2_emissions"),
    "generators": ("name", "bus", "carrier", "p_nom", "efficiency", "marginal_cost"),
    "generators-p_max_pu": ("snapshot",),
    "loads": ("name", "bus", "carrier", "p_set"),
    "loads-p_set": ("snapshot",),
    "lines": ("name", "bus0", "bus1", "length", "type", "r", "x", "s_nom"),
    "links": ("name", "bus0", "bus1", "carrier", "p_nom", "efficiency", "marginal_cost"),
    "storage_units": ("name", "bus", "carrier", "p_nom", "max_hours", "efficiency_store", "efficiency_dispatch", "marginal_cost"),
    "stores": ("name", "bus", "carrier", "e_nom", "marginal_cost"),
    "RAGNAROK_PeriodBudgets": ("name", "measure", "carrier", "generator", "period", "start", "end", "sense", "value"),
}


def _filled() -> dict[str, list[dict[str, Any]]]:
    """What the template states: the format version, and the list of run settings, each with the value of the project Settings."""
    return {run_settings.SHEET: run_settings.sheet_rows({}, []), "RAGNAROK_Schema": [{"ragnarok_schema_version": 5}]}


def template_model() -> dict[str, list[dict[str, Any]]]:
    """The template as ``{sheet: rows}``: the input sheets without a row."""
    return {**{sheet: [] for sheet in SHEETS}, **_filled()}


def template_xlsx() -> bytes:
    """The template as an Excel workbook: README first, then the model, settings and budgets sheets."""
    filled = _filled()
    frames = {**{name: pd.DataFrame(columns=list(columns)) for name, columns in SHEETS.items()}, **{name: pd.DataFrame(rows) for name, rows in filled.items()}}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(_README, columns=["topic", "what to do"]).to_excel(writer, sheet_name=README_SHEET, index=False)
        for name, frame in frames.items():
            frame.to_excel(writer, sheet_name=name[:31], index=False)
        for ws in writer.book.worksheets:
            for col in ws.columns:
                width = max(len(str(c.value or "")) for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 80)
    return buf.getvalue()
