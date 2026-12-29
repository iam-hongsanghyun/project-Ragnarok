"""The ``p2x`` plant type: the P2X chain (:func:`.chains.build_chain`, not duplicated) as one composite.

The builder is :mod:`backend.app.composites`; ``hooks.py`` registers the type with it.
"""
from __future__ import annotations

from typing import Any

from backend.app.composites.registry import Ctx
from backend.app.hook_registry.table import use

from . import chains, plant_results, rfnbo
from . import technologies as tech

common_fields = use("composites.common_fields")
field = use("composites.field")
fields = use("composites.fields")
num = use("composites.num")
opt = use("composites.opt")
PLANT_COLUMN = use("composites.PLANT_COLUMN")
merge_spec = use("composites.merge_spec")
PlantError = use("composites.types_PlantError")
PlantType = use("composites.PlantType")


def _build_p2x(spec: dict[str, Any], ctx: Ctx, bus: str, r: float | None) -> dict[str, Any]:
    product = fields.choice(spec, "product", chains.ALL_PRODUCTS, "the product of the chain")
    electrolyser = fields.choice(spec, "electrolyserTech", ("aec", "pem"), "the electrolyser technology")
    ext = bool(spec.get("extendable"))
    mw = num(spec.get("offtakeMw"))
    chain: dict[str, Any] = {
        "chainId": ctx.pid, "anchorBus": bus, "discountRate": r, "products": ["H2"] if product == "H2" else ["H2", product],
        "electrolyser": {"tech": electrolyser, "extendable": ext, "pNom": num(spec.get("pNom")), "pNomMax": opt(spec.get("pNomMax")),
                         **({"buildYear": int(num(spec["buildYear"]))} if opt(spec.get("buildYear")) else {})},
        "storage": {"type": str(spec.get("storage") or "none"), "compressor": bool(spec.get("storageCompressor")),
                    "extendable": bool(spec.get("storageExtendable")), "eNom": spec.get("storageMwh")},
        "co2": {"source": spec.get("co2Source")}, "params": dict(spec.get("params") or {}),
        "offtake": {product: {"mode": "flat", "mw": mw}} if mw > 0 else {},
    }
    if product != "H2":
        chain["synthesis"] = {product: {"extendable": bool(spec.get("synthesisExtendable")), "pNom": spec.get("synthesisMw")}}
        chain["productStorage"] = {product: {"enabled": bool(spec.get("productTank")), "extendable": bool(spec.get("productTankExtendable")), "eNom": spec.get("productTankMwh")}}
    if spec.get("h2Bus"):
        chain["h2Bus"] = str(spec["h2Bus"])
    if product != "H2" and spec.get("productBus"):
        chain["productBuses"] = {product: str(spec["productBus"])}
    if spec.get("designatedGenerators"):
        chain["designatedGenerators"] = [str(g) for g in spec["designatedGenerators"]]
    chain = merge_spec(chain, spec.get("chain") or {})
    chain["chainId"] = ctx.pid
    try:
        built = chains.build_chain(chain, ctx.model)
    except ValueError as exc:
        raise PlantError(str(exc)) from exc
    role_of = {(c["sheet"], c["name"]): role for role, c in built["registry"]["components"].items()}
    for sheet, rows in built["fragment"]["sheets"].items():
        if "-" not in sheet:
            for row in rows:
                row[PLANT_COLUMN] = ctx.pid
                if sheet != chains.REGISTRY_SHEET:
                    ctx.components.append({"sheet": sheet, "name": str(row["name"]), "role": role_of.get((sheet, str(row["name"])), sheet)})
        ctx.sheets[sheet].extend(rows)
    ctx.summary.extend(built["summary"])
    ctx.warnings.extend(w for w in built["warnings"] if not (product != "H2" and w.startswith("No H2 offtake")))
    if "snapshots" in built["fragment"]:
        ctx.extra_fragment["snapshots"] = built["fragment"]["snapshots"]
    return {"main": built["registry"]["components"]["electrolyser"], "capacityMwEl": None if ext else num(spec.get("pNom")),
            "feeders": None, "product": product, "chainId": ctx.pid, "powerSeries": None, "fuelSeries": None}



#: When a technology of the chain matters: ``{technology: {field of the plant: values}}``.
_CARBON = ["MeOH", "eFuel"]
_WHEN: dict[str, dict[str, list[Any]]] = {
    "electrolyser_aec": {"electrolyserTech": ["aec"]}, "electrolyser_pem": {"electrolyserTech": ["pem"]},
    "h2_compressor": {"storage": ["tank", "cavern"], "storageCompressor": [True]},
    "h2_storage_tank": {"storage": ["tank"], "storageCompressor": [False]}, "h2_storage_tank_bare": {"storage": ["tank"], "storageCompressor": [True]},
    "h2_storage_cavern": {"storage": ["cavern"]}, "asu": {"product": ["NH3"]}, "haber_bosch": {"product": ["NH3"]},
    "methanolisation": {"product": ["MeOH"]}, "fischer_tropsch": {"product": ["eFuel"]}, tech.EFUEL: {"product": ["eFuel"]},
    "co2_dac": {"product": _CARBON, "co2Source": ["dac"]}, "co2_point": {"product": _CARBON, "co2Source": ["point"]},
    "nh3_storage": {"product": ["NH3"], "productTank": [True]}, "meoh_storage": {"product": ["MeOH"], "productTank": [True]},
    "efuel_storage": {"product": ["eFuel"], "productTank": [True]},
}


def _load(_: dict[str, Any], rate: float) -> dict[str, Any]:
    return {"params": tech.load_values(None, rate)}


def _upgrade(reg: dict[str, Any], model: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """What a chain of version 1 was built with and its spec does not state: the parts it had by default, and the technology data."""
    chain = next((c for c in rfnbo.registry_chains(model) if c["chainId"] == (reg.get("chainId") or reg.get("plantId"))), {})
    own = (reg.get("spec") or {}).get("chain")
    if isinstance(own, dict):
        own.pop("currencyPerEur", None)                      # the registry holds the costs it was applied to
    params = {f"{t}.{n}": v for t, body in (chain.get("parameters") or {}).items() for n, v in body.items() if n in (tech.PARAMETERS.get(t) or {"parameters": {}})["parameters"]}
    if "eFuel" in (chain.get("lhvKwhPerKg") or {}):
        params.update({f"{tech.EFUEL}.lhv": chain["lhvKwhPerKg"]["eFuel"], f"{tech.EFUEL}.density": chain.get("efuelDensityTPerM3")})
    source = (chain.get("components") or {}).get("co2_supply")
    return {"electrolyserTech": str((chain.get("electrolyser") or {}).get("tech") or "electrolyser_aec").removeprefix("electrolyser_"), "storageExtendable": True,
            "synthesisExtendable": True, "productTank": True, "productTankExtendable": True, **({"co2Source": "dac"} if source else {}), "params": params}


P2X = PlantType(
    id="p2x", part="demand", order=70, label="P2X chain",
    description="Electrolyser, H2 storage and (optionally) ammonia / methanol / e-fuel synthesis with an offtake.",
    fields=[
        *common_fields("Electricity bus (electrolyser input)", "The electricity bus the electrolyser (and any compressor or synthesis) draws from. Blank = the first electricity bus."),
        field("h2Bus", "H2 bus (hydrogen out)", "bus", None, port="h2", blank="create an H2 bus for this composite",
           help="The bus the electrolyser delivers hydrogen to, and the H2 offtake and store sit on. Pick an existing H2 bus to share it (e.g. with a co-firing turbine); blank creates one."),
        field("productBus", "Product bus (NH3 / MeOH / e-fuel out)", "bus", None, port="product", blank="create a product bus",
           help="Only for a derivative product: the bus the synthesis delivers it to. Blank creates one. Ignored for H2."),
        field("designatedGenerators", "Renewable supply matched to (generators)", "generators", [], port="generators",
           blank="none (RFNBO matching has nothing to match to)",
           help="Existing generators the electrolyser is matched to for RFNBO rules (the PPA). Used by the RFNBO rules and the PPA electricity-cost option; no row is changed on them."),
        field("product", "Product", "select", None, options=list(chains.ALL_PRODUCTS), help="Must be chosen."),
        field("electrolyserTech", "Electrolyser", "select", None, options=["aec", "pem"], help="aec = alkaline, pem = proton exchange membrane. Must be chosen."),
        field("offtakeMw", "Product offtake", "number", None, unit="MW (LHV)", minimum=0, blank="none: the chain stays idle", help="Constant demand for the product."),
        field("storage", "H2 storage", "select", "none", options=["none", "tank", "cavern"]),
        field("storageCompressor", "H2 compressor of its own", "bool", False, help="Only with H2 storage. The solver sizes it. Off: the cost of the storage has to include it."),
        field("storageExtendable", "Let the solver size the H2 storage", "bool", False),
        field("storageMwh", "H2 storage size", "number", None, unit="MWh (LHV)", minimum=0, blank="must be stated with a storage, unless the solver sizes it"),
        field("co2Source", "CO2 source", "select", None, options=["dac", "point"], help="Must be chosen for methanol and e-fuel. dac = direct air capture, point = capture at a point source."),
        field("synthesisExtendable", "Let the solver size the synthesis", "bool", False, help="Ammonia, methanol and e-fuel."),
        field("synthesisMw", "Synthesis size", "number", None, unit="MW of H2 in (LHV)", minimum=0, blank="must be stated for ammonia, methanol and e-fuel, unless the solver sizes it"),
        field("productTank", "Product tank", "bool", False, help="A tank for the ammonia, methanol or e-fuel."),
        field("productTankExtendable", "Let the solver size the product tank", "bool", False),
        field("productTankMwh", "Product tank size", "number", None, unit="MWh (LHV)", minimum=0, blank="must be stated with a product tank, unless the solver sizes it"),
        field("params", "Technology values", "params", {}, entries=tech.form_entries(_WHEN),
           help="Costs, inputs and lifetimes of the parts of the chain. State what you know, or load the technology data and edit it."),
        field("chain", "Chain spec overrides", "json", {}, advanced=True, help="Any key of the P2X chain spec (GET /api/p2x/chain/defaults)."),
    ],
    build=_build_p2x,
    load=_load,
    upgrade=_upgrade,
    sheets=(chains.REGISTRY_SHEET,),
    read=plant_results.read_p2x,
)
