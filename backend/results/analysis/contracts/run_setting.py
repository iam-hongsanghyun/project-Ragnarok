"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
when = use("required_inputs.when")

Block = dict[str, Any]

_PPA = "Results > Contracts > PPA contract"

SETTINGS = (
    RunSetting(
        "ppaConfig", "ppa", "PPA valuation",
        default=lambda: {"enabled": False, "owner": "", "volumeType": "generation", "flatMW": None, "strikePrice": None},
        text="Value of a power purchase agreement: {enabled, owner, volumeType, flatMW, strikePrice}. ",
        meaning="PPA contract valuation: fixed-price CfD vs the run's LMP, both sides.",
        reader="backend/results/analysis/contracts/ppa.py",
        fields={
            "enabled": ("boolean", None, "Value the PPA."),
            "owner": ("string", None, "Owner whose generation backs the PPA (volumeType generation)."),
            "volumeType": ("string", None, "generation = the owner's hourly output; flat = a constant block.", ["generation", "flat"]),
            "flatMW": ("number", "MW", "Block size when volumeType is flat."),
            "strikePrice": ("number", "currency/MWh", "Contract strike price."),
        },
        required=(
            Input("ppaConfig", ("strikePrice",), "The strike price (currency/MWh)", _PPA, lambda c, _: c.get("structure") != "cap"),
            Input("ppaConfig", ("capPrice",), "The cap price (currency/MWh)", _PPA, when.one_of("structure", "cap", "collar")),
            Input("ppaConfig", ("owner",), "The owner whose generation backs the contract", _PPA, when.one_of("volumeType", "generation", blank="generation")),
            Input("ppaConfig", ("settlementBus",), "The bus the contract is settled at", _PPA, when.one_of("settlement", "bus")),
            Input("ppaConfig", ("flatMW",), "The block of the contract (MW)", _PPA, when.one_of("volumeType", "flat")),
        ),
        after_solve=True,
    ),
)
