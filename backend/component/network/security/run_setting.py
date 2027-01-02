"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

RunSetting = use("hook_registry.RunSetting")

SETTINGS = (
    RunSetting(
        "securityConstrainedConfig", "sclopf", "security-constrained (N-1)",
        default=lambda: {"enabled": False},
        text="N-1 secure dispatch: {enabled, branchOutages: ['L1', 'Transformer:T1']}; no list = every branch. ",
        meaning="SCLOPF - security-constrained optimal power flow (N-1 line outages inside the solve).",
        reader="backend/run/engine/results/__init__.py (run_pypsa)",
        fields={"enabled": ("boolean", None, "Run SCLOPF.")},
        other_problem=True,
        not_built=True,
    ),
    RunSetting(
        "contingencyConfig", "contingency", "contingency analysis",
        default=lambda: {"enabled": False},
        text="N-1 study after the run, loading of every branch in each single outage: {enabled, branchOutages}. ",
        meaning="N-1 contingency study: branch loading under each single outage.",
        reader="backend/component/network/security/contingency.py",
        fields={
            "enabled": ("boolean", None, "Run the N-1 study."),
            "ratingFactor": ("number", "share of s_nom", "Rating after an outage: a branch is overloaded above ratingFactor x s_nom (1.2 = an emergency rating of 120 %). Optional; absent = 1."),
        },
        optional=("ratingFactor",),
        other_problem=True,
        not_one_problem=True,
        not_built=True,
    ),
    RunSetting(
        "powerFlowConfig", "powerflow", "power flow",
        default=lambda: {"enabled": False, "linear": False},
        text="Power flow instead of an optimisation: {enabled, linear}. ",
        meaning="Power-flow study mode: solve network physics (lpf / pf) instead of an LP.",
        reader="backend/component/network/security/power_flow.py",
        fields={
            "enabled": ("boolean", None, "Run a power-flow study instead of an LP."),
            "linear": ("boolean", None, "true = linear DC lpf(); false = AC Newton-Raphson pf()."),
        },
        bounds={"xTol": {"above": 0}},
        other_problem=True,
        not_one_problem=True,
        not_built=True,
    ),
)
