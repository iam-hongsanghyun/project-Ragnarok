"""What the module states of its run settings (:mod:`backend.app.hook_registry.statements`)."""
from __future__ import annotations

from typing import Any

from backend.app.hook_registry.table import use

Input = use("required_inputs.Input")
RunSetting = use("hook_registry.RunSetting")
is_given = use("required_inputs.is_given")
number = use("utils.number")
when = use("required_inputs.when")

Block = dict[str, Any]

_RESERVE = "Market > Reserves > Operating reserve"


def _reserve_share(cfg: Block, _model: dict[str, Any]) -> bool:
    # With regions, each states its own; they are checked together with the requirement they give.
    return cfg.get("requirementType") in ("fraction", "both") and not is_given(cfg.get("regionColumn"))


def _fixed_reserve(cfg: Block, _model: dict[str, Any]) -> bool:
    # A requirement for the forecast error of wind and solar is one too.
    errors = (cfg.get("windError"), cfg.get("solarError"), *(cfg.get("carrierErrors") or {}).values())
    return cfg.get("requirementType") == "fixed" and not is_given(cfg.get("regionColumn")) and not any(number(v) > 0 for v in errors)


SETTINGS = (
    RunSetting(
        "reserveConfig", "reserve", "operating reserve",
        default=lambda: {"enabled": False, "requirementType": "fraction", "fraction": None, "providers": "all", "reserveCost": 0},
        text="Operating reserve held beside the dispatch: {enabled, requirementType, fraction, requirementMw, providers, ...}. ",
        meaning="Operating-reserve co-optimisation: units keep headroom; a reserve price is reported next to the energy price. Not with stochastic.",
        reader="backend/market/market/reserves/reserves.py",
        fields={
            "enabled": ("boolean", None, "Co-optimise reserve. The generators sheet column reserve_max_pu (share of p_nom, 0-1) caps what one unit holds."),
            "name": ("string", None, "Name of this product, upward, in the results (default Reserve)."),
            "requirementType": ("string", None, "fraction of demand, the largest unit (with the capacity this run chooses for an extendable generator; a row counts as one unit), both (their sum), or fixed (requirementMw alone).", ["fraction", "largestUnit", "both", "fixed"]),
            "fraction": ("number", "fraction of demand", "Reserve held, 0.1 = 10%."),
            "requirementMw": ("number", "MW", "A fixed reserve added to the requirement at every snapshot (a grid code's MW); the whole requirement when requirementType is fixed."),
            "providers": ("string", None, "thermal excludes variable renewables.", ["all", "thermal"]),
            "providerSelector": ("string", None, "Only generators this selector names hold reserve: column=value|value&column2=value on the generators sheet (else the generator's bus), e.g. fuel=coal|lng."),
            "spinning": ("boolean", None, "Only a generating unit holds reserve: r <= (1 - m) / m x p for a plain generator, p + r <= available x status for a committable one. Needs minStableLoad."),
            "minStableLoad": ("number", "fraction of available output", "Minimum stable load m in (0, 1) for the spinning rule; the generators sheet column reserve_min_load_pu overrides it per generator."),
            "includeStorageUnits": ("boolean", None, "Storage units hold reserve from standstill, within their discharge headroom and stored energy, also those whose size the run chooses."),
            "includeFlexDemand": ("boolean", None, "Flexible demand (RAGNAROK_FlexDemand: shift, reduce, serve, at its sites) holds reserve too: what it can draw less now and still make up by its deadline or closing, a reduction within its energy and its limits on calls."),
            "flexDemandNames": ("string", None, "Only these flexible demand resources, separated by commas. Blank = all. A site holds for the resource it serves."),
            "reserveDurationHours": ("number", "hours", "How long a storage unit or flexible demand must be able to sustain its reserve (default 1)."),
            "reserveCost": ("number", "currency per MW and hour", "Cost of holding reserve added to the objective (usually 0)."),
            "shortfallPrice": ("number", "currency per MW and hour", "Penalty for reserve that is missing, above 0. The reserve price then never goes above it, and the result states the shortfall. null = the requirement must hold, and a run that cannot hold it has no solution, also with load shedding. Below the cost of load shedding, reserve is given up before load is shed."),
            "windError": ("number", "share of available wind output", "Added to the requirement for the forecast error of wind, 0.1 = 10%. null or 0 = none."),
            "solarError": ("number", "share of available solar output", "Added to the requirement for the forecast error of solar. null or 0 = none."),
            "carrierErrors": ("object", "share of available output", "Forecast error by carrier, as {carrier: share}: any carrier, whatever its name. It takes the place of windError or solarError for that carrier."),
            "largestUnitCount": ("number", "times", "How often the largest unit counts: 2 = two units of that size lost at once. null = 1."),
            "responseMinutes": ("number", "minutes", "Response time, above 0: a generator holds at most what it can ramp in this time. The rate comes from RAGNAROK_TimeUnits, else from ramp_limit_up / ramp_limit_down. null = no ramp limit on the reserve."),
            "regionColumn": ("string", None, "Requirement by region: a column of the buses sheet whose values are the regions, e.g. region. Every region then has a requirement and a price of its own, from the load, the units and the wind and solar at its buses, held by the units, storage and flexible demand there. Blank = one requirement for the whole system. A MW held for this product counts for no other one, also not for one of the whole system. Not with the auction."),
            "regions[]": ("object[]", None, "With regionColumn: what differs by region, one row each. A null field has the value of this product; a region without a row has all of them."),
            "regions[].region": ("string", None, "Value of the column."),
            "regions[].requirementType": ("string", None, "As above; none = this region has no requirement (it may still hold reserve for others).", ["fraction", "largestUnit", "both", "fixed", "none"]),
            "regions[].fraction": ("number", "fraction of demand in the region", "As above."),
            "regions[].requirementMw": ("number", "MW", "As above. fixed with 0 = no requirement."),
            "regions[].windError": ("number", "share of available wind output in the region", "As above."),
            "regions[].solarError": ("number", "share of available solar output in the region", "As above."),
            "regions[].shortfallPrice": ("number", "currency per MW and hour", "Penalty for what is missing in this region."),
            "regionSharing[]": ("object[]", None, "With regionColumn: how much reserve may be held in other regions. Without a row a region holds all of its own. Line capacity between the regions is not checked: state what the lines allow."),
            "regionSharing[].to": ("string", None, "The region the reserve is for."),
            "regionSharing[].from": ("string", None, "The region that holds it; null = all other regions together. With both kinds of rows, both limits hold."),
            "regionSharing[].mostMw": ("number", "MW", "Most MW at any time; null or 0 = none."),
            "products[]": ("object[]", None, "Further reserve products, up or down, held at the same time. A unit cannot use the same headroom, ramp or stored energy for two of them. A null field is not set. minStableLoad of this block serves all."),
            "products[].name": ("string", None, "Name of the product; each one its own."),
            "products[].direction": ("string", None, "up: more output on call. down: less output on call, held in the room above the minimum output (storage: less discharge or more charging).", ["up", "down"]),
            "products[].requirementType": ("string", None, "As above, fixed when not stated. A downward product takes fraction or fixed.", ["fraction", "largestUnit", "both", "fixed"]),
            "products[].fraction": ("number", "fraction of demand", "Needed for fraction and both."),
            "products[].requirementMw": ("number", "MW", "As above."),
            "products[].windError": ("number", "share of available wind output", "As above."),
            "products[].solarError": ("number", "share of available solar output", "As above."),
            "products[].carrierErrors": ("object", "share of available output", "As above."),
            "products[].largestUnitCount": ("number", "times", "As above. Only for an upward product."),
            "products[].responseMinutes": ("number", "minutes", "As above. All products with this response time or a shorter one come out of one ramp."),
            "products[].includeFlexDemand": ("boolean", None, "Flexible demand holds it too. Down: it draws more now and less later. The same MW never serves two products."),
            "products[].flexDemandNames": ("string", None, "As above."),
            "products[].reserveDurationHours": ("number", "hours", "How long a storage unit or flexible demand must be able to give it (default 1)."),
            "products[].providers": ("string", None, "As above (default all).", ["all", "thermal"]),
            "products[].providerSelector": ("string", None, "As above."),
            "products[].spinning": ("boolean", None, "Only a generating unit holds it. Not set: a unit that is off may hold an upward product."),
            "products[].includeStorageUnits": ("boolean", None, "Storage units hold it too."),
            "products[].reserveCost": ("number", "currency per MW and hour", "Cost of holding it (usually 0)."),
            "products[].shortfallPrice": ("number", "currency per MW and hour", "Penalty for what is missing of this product. null = it must be held."),
            "products[].regionColumn": ("string", None, "This product by region, as above. Blank = for the whole system."),
            "products[].regions[]": ("object[]", None, "As regions[] above, with the same fields. A downward product takes no largest unit."),
            "products[].regions[].region": ("string", None, "Value of the column."),
            "products[].regions[].requirementType": ("string", None, "As regions[].requirementType above.", ["fraction", "largestUnit", "both", "fixed", "none"]),
            "products[].regions[].fraction": ("number", "fraction of demand in the region", "As above."),
            "products[].regions[].requirementMw": ("number", "MW", "As above. fixed with 0 = no requirement."),
            "products[].regions[].windError": ("number", "share of available wind output in the region", "As above."),
            "products[].regions[].solarError": ("number", "share of available solar output in the region", "As above."),
            "products[].regions[].shortfallPrice": ("number", "currency per MW and hour", "Penalty for what is missing in this region."),
            "products[].regionSharing[]": ("object[]", None, "As regionSharing[] above, with the same fields."),
            "products[].regionSharing[].to": ("string", None, "The region the reserve is for."),
            "products[].regionSharing[].from": ("string", None, "The region that holds it; null = all other regions together. With both kinds of rows, both limits hold."),
            "products[].regionSharing[].mostMw": ("number", "MW", "Most MW at any time; null or 0 = none."),
        },
        required=(
            Input("reserveConfig", ("requirementType",), "The kind of the reserve requirement (fraction, largestUnit, both, fixed)", _RESERVE),
            Input("reserveConfig", ("fraction",), "The reserve as a share of the load", _RESERVE, _reserve_share),
            Input("reserveConfig", ("requirementMw",), "The fixed reserve requirement (MW)", _RESERVE, _fixed_reserve),
            Input("reserveConfig", ("minStableLoad",), "The minimum stable load of a unit (share of its available output)", _RESERVE, when.on("spinning")),
            Input("reserveConfig", ("reserveDurationHours",), "The time that storage or flexible demand must be able to hold the reserve (h)", _RESERVE,
                  lambda c, _: bool(c.get("includeStorageUnits") or c.get("includeFlexDemand"))),
        ),
    ),
)
