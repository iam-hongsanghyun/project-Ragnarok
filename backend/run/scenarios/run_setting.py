"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.app.hook_registry.table import use

from . import presets

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
when = use("required_inputs.when")
with_lists = use("hook_registry.with_lists")

Block = dict[str, Any]

_RISK = "Structure > Horizon > Risk (CVaR)"
_SAMPLING = "Structure > Horizon > Sampled blocks (or Write sample, for a sample written into the workbook)"
_ROLLING = "Structure > Horizon > Rolling horizon, or in the run setting"


def _fixed_windows(cfg: Block, _model: dict[str, Any]) -> bool:
    """Windows of a fixed length need one; a window per calendar month has its own."""
    return str(cfg.get("window") or "hours").strip().lower() != "month"


SETTINGS = (
    RunSetting(
        "pathwayConfig", "planning", "investment periods",
        default=lambda: {
            "planningMode": "single_period",
            "enabled": False,
            "snapshotMappingMode": "explicit_period_column",
            "periods": [],
            "selectedPeriod": None,
        },
        clone=lambda c: {**deepcopy(c), "periods": [dict(row) for row in c["periods"]]},
        text="Multi-period pathway: {enabled, periods: [{period (year), objectiveWeight, yearsWeight}], snapshotMappingMode: "
             "explicit_period_column|repeat_all_snapshots}. ",
        meaning="Multi-year investment pathway (PyPSA investment periods): capacity is optimised across periods, each weighted. Needs a 'period' column on every snapshots row (snapshotMappingMode explicit_period_column) and enabled=true.",
        reader="backend/run/engine/pathway.py (parse_pathway_config), run/engine/network/validators.py",
        fields={
            "planningMode": ("string", None, "Mirrors enabled; the backend reads enabled.", ["single_period", "pathway"]),
            "enabled": ("boolean", None, "Run as a multi-period pathway."),
            "snapshotMappingMode": ("string", None, "explicit_period_column: every snapshots row has a 'period' value matching periods[]; repeat_all_snapshots: every period reuses all snapshots.", ["explicit_period_column", "repeat_all_snapshots"]),
            "periods[]": ("object[]", None, "Investment periods, increasing and unique."),
            "periods[].period": ("integer", "year", "Period label (e.g. 2030); must equal the snapshots 'period' values."),
            "periods[].objectiveWeight": ("number", "-", "Weight of this period's cost in the objective."),
            "periods[].yearsWeight": ("number", "years", "Number of years the period represents (annuity/OPEX weighting)."),
            "socialDiscountRate": ("number", "fraction per year", "Sets the objective weight of every period: the value at the first period of one unit of money in each year the period stands for, "
                                   "sum over k of (1+r)^-(period - first + k), k = 0 .. yearsWeight - 1 (0.03 = 3 %; 0 = the years themselves; above -1). The typed objectiveWeight is then not used, and the run notes show the weights. "
                                   "Optional; absent or null = the typed weights."),
            "selectedPeriod": ("integer", "year", "UI cursor (which period is shown); the builder fills it with the first period when unset."),
        },
        optional=("socialDiscountRate",),
        unread=("planningMode",),
        other_problem=True,
    ),
    RunSetting(
        "rollingConfig", "rolling", "rolling windows",
        default=lambda: {
            "enabled": False,
            "horizonSnapshots": None,
            "overlapSnapshots": None,
            "stepSnapshots": None,
        },
        clone=lambda c: presets.normalize_rolling_config(dict(c)),
        meaning="Rolling-horizon dispatch: PyPSA solves overlapping windows in sequence, carrying storage state, dispatch and commitment across them. Window and overlap are given in HOURS and converted with the weights the run uses. Cyclic storage is refused (visible step: POST /api/model/make-noncyclic).",
        any_case=("window",),
        reader="backend/run/engine/rolling.py",
        fields={
            "enabled": ("boolean", None, "Solve in rolling windows."),
            "horizonHours": ("number", "hours", "Window length in hours; converted to snapshots as ceil(hours / step) with the run's weights. Wins over horizonSnapshots. One of the two is needed while rolling is on (not for calendar-month windows); no default."),
            "overlapHours": ("number", "hours", "Overlap between consecutive windows in hours (0 <= overlap < horizon). This or overlapSnapshots is needed while rolling is on (not for calendar-month windows); no default, 0 = none."),
            "terminalSoc": ("boolean", None, "Soft terminal state of charge on the LAST window (RE7): storage units and stores must end the horizon with at least their horizon-start energy, "
                            "enforced as soc_end + shortfall >= initial with a penalised shortfall (options.rollingConfig.terminalSocPenalty), so it can never make a window infeasible. "
                            "An explicit option of the rolling module, default OFF; declared in the run notes when on. Ignored in pathway runs."),
            "horizonSnapshots": ("integer", "snapshots", "Window length in snapshots (old presets; ignored when horizonHours is set)."),
            "overlapSnapshots": ("integer", "snapshots", "Overlap in snapshots (old presets; ignored when overlapHours is set)."),
            "stepSnapshots": ("integer", "snapshots", "horizon - overlap; derived and echoed by the UI, the backend recomputes it."),
        },
        bounds={"horizonSnapshots": {"least": 1}, "overlapSnapshots": {"least": 0}, "terminalSocPenalty": {"least": 0}},
        required=(
            Input("rollingConfig", ("horizonHours", "horizonSnapshots"), "The length of a rolling window (h)", f"{_ROLLING} rollingWindowHours", _fixed_windows),
            Input("rollingConfig", ("overlapHours", "overlapSnapshots"), "The overlap of the rolling windows (h; 0 = none)", f"{_ROLLING} rollingOverlapHours", _fixed_windows),
        ),
        in_parts=True,
        not_one_problem=True,
        not_built=True,
    ),
    RunSetting(
        "samplingConfig", "sampling", "sampled blocks",
        default=lambda: {"enabled": False, "mode": None, "blockSize": None, "blockCount": None, "gapSnapshots": None},
        clone=presets.normalize_sampling_config,
        text="Test run on sampled blocks of the window: {enabled, mode: count|gap|average, blockSize, blockCount, gapSnapshots, ...}. ",
        meaning="Sampled snapshot blocks ('test run'): solve a reduced, re-weighted snapshot set that represents the full window.",
        reader="backend/run/engine/sampling.py",
        fields={
            "enabled": ("boolean", None, "Solve sampled blocks instead of the whole window."),
            "mode": ("string", None, "count = N equally spaced blocks; gap = block + gap repeating; average = ONE synthetic block of the positional mean of all periods ('average week'). Needed while sampling is on; no default.", ["count", "gap", "average"]),
            "blockSize": ("integer", "snapshots", "Snapshots per block (>= 1). Needed while sampling is on; no default."),
            "blockCount": ("integer", "blocks", "Blocks (>= 1). Needed for mode count; no default."),
            "gapSnapshots": ("integer", "snapshots", "Skipped snapshots between blocks (>= 0). Needed for mode gap; no default."),
            "scaleStartUpCosts": ("boolean", None, "Multiply start_up_cost / shut_down_cost of committable units by the representation factor (PyPSA charges them per event, unweighted). Default true; declared in the run notes."),
        },
        bounds={"blockSize": {"least": 1}, "blockCount": {"least": 1}, "gapSnapshots": {"least": 0}},
        required=(
            Input("samplingConfig", ("mode",), "The kind of sampling (count, gap, average)", _SAMPLING),
            Input("samplingConfig", ("blockSize",), "The size of a sampled block (snapshots)", _SAMPLING),
            Input("samplingConfig", ("blockCount",), "The number of sampled blocks", _SAMPLING, when.one_of("mode", "count")),
            Input("samplingConfig", ("gapSnapshots",), "The gap between sampled blocks (snapshots; 0 = none)", _SAMPLING, when.one_of("mode", "gap")),
        ),
        other_problem=True,
    ),
    RunSetting(
        "mgaConfig", "mga", "near-optimal alternatives (MGA)",
        default=lambda: {"enabled": False, "slack": None, "carriers": []},
        clone=with_lists("carriers"),
        text="Near-optimal capacity mixes: {enabled, slack (share of cost above the optimum; 0 = none, a run needs it stated), carriers ([] = all that can expand; "
             "one that cannot is named in the notes)}. ",
        meaning="Modelling-to-generate-alternatives: map the near-optimal capacity space around the cost optimum.",
        reader="backend/run/engine/results/mga.py",
        fields={
            "enabled": ("boolean", None, "Run MGA after the optimum."),
            "slack": ("number", "fraction of optimal cost", "Alternatives stay within 1 + slack of the optimal cost. 0 is 0; a run without a slack is refused."),
            "carriers": ("string[]", None, "Extendable-generator carriers to explore; empty = all. One that cannot expand is named in the notes; none that can: refused. options.limits.limitMgaCarriers limits how many are explored."),
        },
        bounds={"maxParallel": {"least": 1}},
        required=(
            Input("mgaConfig", ("slack",), "The cost slack (share of the least cost, 0 or more: 0.02 = up to 2 % dearer)", "Structure > Horizon > Near-optimal (MGA)"),
        ),
        solves_again=True,
        other_problem=True,
        not_built=True,
    ),
    RunSetting(
        "twoStage", "twoStage", "two stages (commitment, then dispatch)",
        stored="advanced",
        default=lambda: False,
        text="Size capacities on the LP relaxation, fix them, re-solve the dispatch.",
        kind="bool",
        unit="true/false",
        as_option=lambda on: {"enabled": True} if on else None,
        in_parts=True,
        not_one_problem=True,
    ),
    RunSetting(
        "riskPreference", "riskTwoStage", "risk preference (CVaR)",
        stored="advanced",
        default=lambda: None,
        text="CVaR in stochastic mode: {alpha, omega}. {} = risk-neutral.",
        unit="fractions",
        required=(
            Input("riskPreference", ("alpha",), "The confidence level of the CVaR (0 to 1)", _RISK, switch=""),
            Input("riskPreference", ("omega",), "The weight of the CVaR (0 to 1)", _RISK, switch=""),
        ),
        keys=("alpha", "omega"),
        as_option=lambda given: {k: given.get(k) for k in ("alpha", "omega")} if given else None,
    ),
)
