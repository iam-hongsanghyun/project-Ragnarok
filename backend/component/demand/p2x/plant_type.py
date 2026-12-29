"""The ``p2x`` plant type: the P2X chain (:func:`.chains.build_chain`, not duplicated) as one composite.

The builder is :mod:`backend.app.composites`; ``hooks.py`` registers the type with it.
"""
from __future__ import annotations

from typing import Any

from backend.app.composites.registry import Ctx
from backend.app.hook_registry.table import use

from . import chains, plant_results

common_fields = use("composites.common_fields")
field = use("composites.field")
num = use("composites.num")
opt = use("composites.opt")
PLANT_COLUMN = use("composites.PLANT_COLUMN")
merge_spec = use("composites.merge_spec")
PlantError = use("composites.types_PlantError")
PlantType = use("composites.PlantType")


def _build_p2x(spec: dict[str, Any], ctx: Ctx, bus: str, r: float) -> dict[str, Any]:
    product = str(spec.get("product") or "H2")
    if product not in chains.ALL_PRODUCTS:
        raise PlantError(f"product must be one of {list(chains.ALL_PRODUCTS)}, got {product!r}.")
    ext = bool(spec.get("extendable"))
    mw = num(spec.get("offtakeMw"))
    chain: dict[str, Any] = {
        "chainId": ctx.pid, "anchorBus": bus, "discountRate": r, "products": ["H2"] if product == "H2" else ["H2", product],
        "electrolyser": {"tech": "aec", "extendable": ext, "pNom": num(spec.get("pNom")), "pNomMax": opt(spec.get("pNomMax")),
                         **({"buildYear": int(num(spec["buildYear"]))} if opt(spec.get("buildYear")) else {})},
        "storage": {"type": str(spec.get("storage") or "tank")},
        "offtake": {product: {"mode": "flat", "mw": mw}} if mw > 0 else {},
    }
    if spec.get("currencyPerEur") not in (None, ""):
        chain["currencyPerEur"] = spec["currencyPerEur"]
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
    return {"technologies": list(built["registry"]["parameters"]), "main": built["registry"]["components"]["electrolyser"], "capacityMwEl": None if ext else num(spec.get("pNom")),
            "feeders": None, "product": product, "chainId": ctx.pid, "powerSeries": None, "fuelSeries": None}


P2X = PlantType(
    id="p2x", part="demand", order=70, label="P2X chain", technology="p2x (P2X technologies file)",
    description="Electrolyser, H2 storage and (optionally) ammonia / methanol / e-fuel synthesis with an offtake, from the P2X technology data.",
    fields=[
        *common_fields("Electricity bus (electrolyser input)", "The electricity bus the electrolyser (and any compressor or synthesis) draws from. Blank = the first electricity bus."),
        field("h2Bus", "H2 bus (hydrogen out)", "bus", None, port="h2", blank="create an H2 bus for this composite",
           help="The bus the electrolyser delivers hydrogen to, and the H2 offtake and store sit on. Pick an existing H2 bus to share it (e.g. with a co-firing turbine); blank creates one."),
        field("productBus", "Product bus (NH3 / MeOH / e-fuel out)", "bus", None, port="product", blank="create a product bus",
           help="Only for a derivative product: the bus the synthesis delivers it to. Blank creates one. Ignored for H2."),
        field("designatedGenerators", "Renewable supply matched to (generators)", "generators", [], port="generators",
           blank="none (RFNBO matching has nothing to match to)",
           help="Existing generators the electrolyser is matched to for RFNBO rules (the PPA). Used by the RFNBO rules and the PPA electricity-cost option; no row is changed on them."),
        field("product", "Product", "select", "H2", options=list(chains.ALL_PRODUCTS)),
        field("storage", "H2 storage", "select", "tank", options=["none", "tank", "cavern"]),
        field("offtakeMw", "Product offtake", "number", 30.0, unit="MW (LHV)", help="Constant demand for the product."),
        field("currencyPerEur", "Project currency for 1 EUR", "number", None, unit="currency/EUR", advanced=True, minimum=0, blank="costs written unconverted",
           help="The technology costs are in EUR. They are multiplied by this; numbers of your own in the chain spec are not."),
        field("chain", "Chain spec overrides", "json", {}, advanced=True, help="Any key of the P2X chain spec (GET /api/p2x/chain/defaults)."),
    ],
    build=_build_p2x,
    data_file="p2x",
    sheets=(chains.REGISTRY_SHEET,),
    read=plant_results.read_p2x,
)
