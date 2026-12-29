"""Results of a P2X composite: hydrogen out, electricity in, and the levelised cost of the chain (:mod:`.results`)."""
from __future__ import annotations

from backend.app.composites.results import PlantRead
from backend.app.hook_registry.table import use

from . import results

energy = use("composites.energy")


def read_p2x(plant: PlantRead) -> None:
    """The electrolyser is the main component: its output is the H2 on bus1 (MWh LHV), its input the electricity on bus0 (the size is MW_el)."""
    run, main, out = plant.run, plant.main, plant.out
    if main and main["sheet"] == "links":
        electricity = energy(run, run.col("links-p0", main["name"]))
        out["generationMwh"] = energy(run, -run.col("links-p1", main["name"]))
        out["electricityInMwh"] = electricity
        out["outputCarrier"] = "H2 (MWh LHV)"
        out["capacityMwEl"] = plant.capacity
        out["capacityFactor"] = electricity / (plant.capacity * plant.hours) if plant.capacity > 0 and plant.hours > 0 else 0.0
        out["fullLoadHours"] = electricity / plant.capacity if plant.capacity > 0 else 0.0
    try:
        res = results.p2x_results({"model": run.model, "result": {"outputs": {"series": run.series, "static": run.static}, "runMeta": run.meta},
                                   "options": run.options, "scenario": run.scenario}, chain_id=plant.plant_id)
        out["p2x"] = {"lcohPerKg": res["lcoh"]["perKg"], "h2Tonnes": res["electrolyser"]["h2Tonnes"],
                      "electrolyserCapacityFactor": res["electrolyser"]["capacityFactor"],
                      "products": {k: {"costPerTonne": v["costPerTonne"], "producedTonnes": v["producedTonnes"]} for k, v in res["products"].items()}}
        out["warnings"].extend(x["message"] for x in (res["lcoh"], *res["products"].values()) if x.get("message"))
    except results.P2XResultsError as exc:
        out["warnings"].append(f"P2X results unavailable: {exc}")
