"""Registers the run options of the rolling horizon and of sampling that only an API client sends; the engine reads them."""
from __future__ import annotations

from .reference import RunOption, register_options

register_options([
    RunOption("options.rollingConfig.horizonHours", "number", "Rolling window in hours (converted to snapshots with the run's weights).", None, "hours",
              None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.rollingConfig.overlapHours", "number", "Rolling overlap in hours.", None, "hours",
              None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.rollingConfig.window", "string", "Rolling windows: 'hours' (fixed length, horizonHours / overlapHours) or 'month' "
              "(one window per calendar month of the snapshots; each solves lookaheadDays of the next month and commits its own month only; "
              "period budgets of a month inside its window apply in full).", "hours", None, ["hours", "month"],
              "backend/run/engine/rolling.py (month_windows, optimize_windows)", "api", "rolling"),
    RunOption("options.rollingConfig.lookaheadDays", "number", "Calendar-month windows: days of the next month each window also solves "
              "(not committed; re-solved by the next window).", 0, "days", None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.samplingConfig.scaleStartUpCosts", "boolean", "Test-run sampling: multiply start_up_cost / shut_down_cost of committable units by the "
              "representation factor (PyPSA charges them per event, unweighted).", True, None, None, "backend/run/engine/sampling.py (apply_test_run_sampling)", "api", "sampling"),
])
