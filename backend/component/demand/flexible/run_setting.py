"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
with_lists = use("hook_registry.with_lists")

_FLEXIBLE = "Component > Demand > Flexible demand > Demand response"

SETTINGS = (
    RunSetting(
        "demandResponseConfig", "demandResponse", "demand response",
        default=lambda: {
            "enabled": False,
            "loads": [],
            "shiftFraction": None,
            "maxShiftHours": None,
            "elasticEnabled": False,
            "elasticFraction": None,
            "wtpMax": None,
            "elasticTiers": 4,
        },
        clone=with_lists("loads"),
        text="Shiftable and price-elastic load: {enabled, loads, shiftFraction, maxShiftHours, elasticEnabled, elasticFraction, wtpMax, elasticTiers}. The run reads the "
             "rows apply_demand_response writes from it. ",
        meaning="Demand response: shiftable load (energy conserved) and optional price-elastic demand. The visible step POST /api/demand-response/apply writes the dr_* rows into the workbook and the run builds them; a workbook without those rows is rewired at build time (legacy, said in the notes).",
        reader="backend/component/demand/flexible",
        fields={
            "enabled": ("boolean", None, "Make loads shiftable."),
            "loads": ("string[]", None, "Load names to make shiftable; empty = all loads."),
            "shiftFraction": ("number", "fraction of peak 0-1", "Buffer power as a share of each load's peak."),
            "maxShiftHours": ("number", "hours", "Buffer duration (shiftable energy = power x hours)."),
            "elasticEnabled": ("boolean", None, "Also model price-elastic demand."),
            "elasticFraction": ("number", "fraction 0-1", "Share of each load that is price-responsive."),
            "wtpMax": ("number", "currency/MWh", "Highest willingness-to-pay tier; the curve ramps down to ~0."),
            "elasticTiers": ("integer", None, "Number of equal steps the demand curve is cut into."),
        },
        required=(
            Input("demandResponseConfig", ("shiftFraction",), "The share of the peak that can be shifted", _FLEXIBLE, None),
            Input("demandResponseConfig", ("maxShiftHours",), "The longest shift (h)", _FLEXIBLE, None),
            Input("demandResponseConfig", ("elasticFraction",), "The share of each load that follows the price", _FLEXIBLE, None),
            Input("demandResponseConfig", ("wtpMax",), "The highest price that elastic demand is willing to pay (currency/MWh)", _FLEXIBLE, None),
            Input("demandResponseConfig", ("elasticTiers",), "The number of steps of the demand curve", _FLEXIBLE, None),
        ),
    ),
    RunSetting(
        "flexDemandFixed", "demandResponse", "flexible demand that stands still",
        stored="advanced",
        default=lambda: False,
        text="Flexible demand stands still: the run shows the system without flexibility, to compare with.",
        kind="bool",
        unit="true/false",
        as_option=lambda on: True if on else None,
    ),
)
