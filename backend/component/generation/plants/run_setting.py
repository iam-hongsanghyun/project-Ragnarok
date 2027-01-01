"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")

_RAMP = "Component > Generation > Plants > Ramp-rate limits"
_OWN_RAMP = "Time units (sheet RAGNAROK_TimeUnits) for each unit, where the unit 'unlimited' says that it has no limit"

SETTINGS = (
    RunSetting(
        "rampConfig", "ramp", "ramp limits",
        default=lambda: {"enabled": False, "rampLimitUp": None, "rampLimitDown": None, "appliesTo": "all"},
        text="Ramp rate of generators that state none: {enabled, rampLimitUp, rampLimitDown (share of capacity per hour), appliesTo}. ",
        meaning="Ramp rate (fraction of p_nom per hour) for generators without their own. A generator that states no ramp and gets none here stops the run by name; one without a limit states unlimited in RAGNAROK_TimeUnits. Written into RAGNAROK_TimeUnits terms and converted for the run's weights; PyPSA's native ramp constraint enforces it (also under rolling horizon and stochastic).",
        reader="backend/run/engine/network/time_units.py (ramp_config_rows)",
        fields={
            "enabled": ("boolean", None, "Hold every generator of the block to a ramp limit: its own, else the rates here; the time-units module converts it for the run's weights and PyPSA's native ramp constraint enforces it."),
            "rampLimitUp": ("number", "fraction of p_nom per hour", "Max upward ramp, 0.5 = 50%/h; 0 = the output cannot rise, null = not stated: every generator then needs its own."),
            "rampLimitDown": ("number", "fraction of p_nom per hour", "Max downward ramp; 0 = the output cannot fall, null = not stated: every generator then needs its own."),
            "appliesTo": ("string", None, "thermal excludes variable renewables.", ["all", "thermal"]),
            "carriers": ("string[]", None, "Generator carriers the rate applies to, in the place of appliesTo. Optional; absent or empty = appliesTo decides."),
        },
        optional=("carriers",),
        required=(
            Input("rampConfig", ("rampLimitUp",), "The upward ramp limit (ramp_limit_up, share of the capacity per hour)", _RAMP, None, _OWN_RAMP),
            Input("rampConfig", ("rampLimitDown",), "The downward ramp limit (ramp_limit_down, share of the capacity per hour)", _RAMP, None, _OWN_RAMP),
        ),
    ),
    RunSetting(
        "cofiringConfig", "cofiring", "gas + H2 co-firing",
        stored="advanced",
        default=lambda: None,
        text="Gas + H2 co-firing limits: {enabled, plants, minShare, maxShare, unit: energy|vol, scope: hourly|period, perPlant}. "
             "{} = the limits stored with each plant.",
        unit="shares as fractions",
        keys=("enabled", "plants", "minShare", "maxShare", "unit", "scope", "perPlant"),
        partly={"plants": [], "minShare": None, "maxShare": None, "unit": "energy", "scope": "hourly", "perPlant": {}},
    ),
)
