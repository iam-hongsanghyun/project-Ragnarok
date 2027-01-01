"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
limit = use("required_inputs.numbers")

SETTINGS = (
    RunSetting(
        "lmpDecompositionConfig", "lmpDecomposition", "LMP decomposition",
        default=lambda: {"enabled": False, "referenceMode": "load-weighted", "referenceBus": ""},
        text="Prices split into energy and congestion: {enabled, referenceMode, referenceBus}. ",
        meaning="Split each bus's LMP into energy + congestion and report congestion rent. Post-process, does not change the solve.",
        any_case=("referenceMode",),
        reader="backend/results/analysis/prices/lmp_decomposition.py",
        fields={
            "enabled": ("boolean", None, "Decompose LMPs."),
            "referenceMode": ("string", None, "How the energy-price reference is chosen.", ["load-weighted", "min", "bus"]),
            "referenceBus": ("string", None, "Bus used as reference when referenceMode is bus."),
        },
        required=(
            Input("lmpDecompositionConfig", ("referenceBus",), "The reference bus", "Results > Prices > LMP decomposition", lambda c, _: str(c.get("referenceMode") or "").lower() == "bus"),
        ),
        limits={"priceTolerance": limit.NOT_BELOW_0, "offBelowMw": limit.NOT_BELOW_0, "congestedAt": ("above 0 and at most 1", lambda x: 0 < x <= 1)},
        always_read=("offBelowMw",),
        after_solve=True,
    ),
)
