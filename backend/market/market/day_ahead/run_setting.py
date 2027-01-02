"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
number = use("utils.number")

Block = dict[str, Any]

_DAY_AHEAD = "Market > Day-ahead > Day-ahead and real time"


def _forecast_error(cfg: Block, _model: dict[str, Any]) -> bool:
    return any(number(v) > 0 for v in (*(cfg.get(k) for k in ("loadErrorPct", "windErrorPct", "solarErrorPct")), *(cfg.get("carrierErrorPct") or {}).values()))


def _default() -> dict[str, Any]:
    return {k: int(v) if isinstance(v, float) and v == int(v) else v for k, v in use("engine.DEFAULTS").items()}


SETTINGS = (
    RunSetting(
        "dayAheadConfig", "dayAhead", "day-ahead and real time",
        default=_default,
        clone=lambda c: {**_default(), **deepcopy(c)},
        text="Day-ahead and real time: each rolling window is planned on a forecast and then operated with the actual values: {enabled, loadErrorPct, "
             "windErrorPct, solarErrorPct, intervalHours, lookaheadHours, slowMinUpHours, reserveHeldPct, ...}. Needs rolling. ",
        meaning="Day-ahead and real time: every rolling window is solved with the forecast of load, wind and solar, which fixes the on/off state of the slow units; the same rows are then solved in short intervals with the actual values. The results are those of real time; result block dayAhead compares both. Limits, fuel contracts and flexible demand count what real time did. Needs rollingConfig; cannot be combined with marketSimConfig.",
        reader="backend/run/engine/day_ahead.py",
        fields={
            "enabled": ("boolean", None, "Solve each rolling window day-ahead and in real time. The column day_ahead_slow (true or false) on the generators or links sheet says for one unit whether its day-ahead state binds."),
            "intervalHours": ("number", "hours", "Length of one real-time interval; null = one snapshot."),
            "lookaheadHours": ("number", "hours", "How far a real-time solve looks past its interval; null = to the end of the day-ahead window. With a number, storage follows its day-ahead level."),
            "loadErrorPct": ("number", "% of the actual load", "Standard deviation of the load forecast error. A load with a column in the sheet RAGNAROK_ForecastLoad (MW per snapshot) uses that forecast instead."),
            "windErrorPct": ("number", "% of the actual output", "The same for generators whose carrier name contains wind; the sheet RAGNAROK_ForecastAvailability (share of capacity per snapshot, one column per generator) replaces it."),
            "solarErrorPct": ("number", "% of the actual output", "The same for generators whose carrier name contains solar or pv."),
            "carrierErrorPct": ("object", "% of the actual output", "Error of the generators of a carrier, as {carrier: %}: any carrier, whatever its name. It takes the place of windErrorPct or solarErrorPct for that carrier. Optional; absent = none."),
            "errorPersistence": ("number", "0-1", "Correlation of an error with that of the hour before; required when an error is stated."),
            "errorCorrelation": ("number", "0-1", "Correlation between the errors of assets of one kind (loads, wind, solar); required when an error is stated."),
            "seed": ("integer", None, "Seed of the random errors."),
            "knownHours": ("number", "hours", "Hours after the interval whose actual values real time knows; later hours keep the day-ahead forecast."),
            "slowMinUpHours": ("number", "hours", "A committable unit with at least this minimum up time is slow: it keeps its day-ahead on/off state."),
            "reserveHeldPct": ("number", "%", "Share of the reserve requirement that stays unused in the interval being settled; 0 = all of it may serve the error."),
            "storageBandPct": ("number", "%", "With lookaheadHours: storage leaves its day-ahead level when prices differ from the day-ahead value of stored energy by more than this."),
            "outages": ("string", None, "Outages of a sample (chain setting outages = samples): known day-ahead, or a surprise until they begin.", ["known", "surprise"]),
            "pricing": ("boolean", None, "Solve each on/off problem once more with the units fixed, for prices and the settlement."),
        },
        optional=("carrierErrorPct",),
        required=(
            Input("dayAheadConfig", ("errorPersistence",), "The persistence of the forecast error from hour to hour (0 to 1; 0 = every hour on its own)", _DAY_AHEAD, _forecast_error),
            Input("dayAheadConfig", ("errorCorrelation",), "The correlation of the forecast error between assets (0 to 1; 0 = every asset on its own)", _DAY_AHEAD, _forecast_error),
        ),
        in_parts=True,
        not_one_problem=True,
        not_built=True,
    ),
)
