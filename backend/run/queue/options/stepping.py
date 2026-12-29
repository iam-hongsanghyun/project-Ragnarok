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
    RunOption("options.rollingConfig.monthStartDay", "integer", "Calendar-month windows: day of the month a window starts on (1 to 28), for a billing or gas month.", 1, "day", None,
              "backend/run/engine/rolling.py (month_windows)", "api", "rolling"),
    RunOption("options.rollingConfig.windowAnchor", "string", "Fixed-length windows: a date (2030-01-07 or 2030-01-07T06:00) at which a window starts; the others start a whole number of steps "
              "(window - overlap) before and after it, so with a step of 168 h every window starts on the same weekday. The first window is shorter where the run starts in between. null = at the first snapshot.",
              None, "date", None, "backend/run/engine/rolling.py (resolve_rolling)", "api", "rolling"),
    RunOption("options.samplingConfig.scaleStartUpCosts", "boolean", "Test-run sampling: multiply start_up_cost / shut_down_cost of committable units by the "
              "representation factor (PyPSA charges them per event, unweighted).", True, None, None, "backend/run/engine/sampling.py (apply_test_run_sampling)", "api", "sampling"),
])
