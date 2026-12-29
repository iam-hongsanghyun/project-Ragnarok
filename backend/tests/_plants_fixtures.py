"""Shared toy networks for the plant tests (not collected: leading underscore)."""
from __future__ import annotations

from typing import Any

import pandas as pd

from backend.app.composites import catalog, technologies
from backend.app.session import fragment_merge

Model = dict[str, list[dict[str, Any]]]
SCENARIO = {"discountRate": 0.05, "carbonPrice": 0.0}


def stamps(hours: int, start: str = "2030-01-01") -> list[str]:
    return [str(t).replace(" ", "T") for t in pd.date_range(start, periods=hours, freq="h")]


def grid(hours: int = 24, load_mw: float = 100.0) -> Model:
    """One AC bus with a constant load and nothing else: every plant brings its own supply."""
    return {
        "buses": [{"name": "grid", "carrier": "AC"}],
        "carriers": [{"name": "AC"}],
        "snapshots": [{"snapshot": s} for s in stamps(hours)],
        "loads": [{"name": "demand", "bus": "grid", "p_set": load_mw}],
    }


def with_h2_window(model: Model, available_hours: int = 12, price: float = 10.0) -> Model:
    """An H2 bus fed by a supplier that is only available in the first ``available_hours`` snapshots."""
    snaps = [r["snapshot"] for r in model["snapshots"]]
    out = {k: list(v) for k, v in model.items()}
    out["buses"] = [*out["buses"], {"name": "h2", "carrier": "H2"}]
    out["carriers"] = [*out["carriers"], {"name": "H2", "co2_emissions": 0.0}]
    out["generators"] = [{"name": "h2_src", "bus": "h2", "carrier": "H2", "p_nom": 500, "marginal_cost": price}]
    out["generators-p_max_pu"] = [{"snapshot": s, "h2_src": 1.0 if i < available_hours else 0.0} for i, s in enumerate(snaps)]
    return out


def file_values() -> dict[str, dict[str, float]]:
    """``{technology: {parameter: value}}`` of the plant technology file, with ``fuels``."""
    data = technologies.load()
    groups = {**{t: body["parameters"] for t, body in data["technologies"].items()}, "fuels": data["fuels"]}
    return {t: {n: float(p["value"]) for n, p in group.items()} for t, group in groups.items()}


#: The choices the types ask for, as the tests of the plants make them where a case is not about them.
CHOICES: dict[str, dict[str, Any]] = {
    "bess": {"cyclicSoc": True, "maxHours": 4}, "cofiring_simple": {"turbine": "ccgt", "h2Share": 0.3, "h2ShareUnit": "vol"},
    "cofiring_network": {"turbine": "ccgt", "blendUnit": "vol", "blendScope": "hourly"}, "pumped_hydro": {"cyclicSoc": True},
    "p2x": {"product": "H2", "electrolyserTech": "aec", "storage": "tank", "storageExtendable": True, "co2Source": "dac", "synthesisExtendable": True, "productTank": True,
            "productTankExtendable": True},
}


def stated(type_id: str, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """``spec`` with every input the type takes stated: the technology data loaded into it, the choices above and a discount rate of 5 %; what ``spec`` says wins."""
    kind = catalog.types.get(type_id)
    given = {**CHOICES.get(type_id, {}), **(spec or {})}
    if type_id != "hydro_cascade" and not {"pNom", "extendable", "configurations"} & set(given):
        given["pNom"] = 100.0
    if type_id == "generator":
        given.setdefault("marginalCost", 0.0)
    loaded = kind.load(catalog.merge_spec(kind.spec(), given), 1.0) if kind.load else {}
    keys = {f["key"] for f in kind.fields}
    return catalog.merge_spec({k: v for k, v in {"discountRate": 0.05, **loaded}.items() if k in keys}, given)


def build(type_id: str, spec: dict[str, Any], model: Model, **more: Any) -> dict[str, Any]:
    """:func:`catalog.build_plant` with every input stated (:func:`stated`)."""
    return catalog.build_plant(type_id, stated(type_id, spec), model, **more)


def add_plant(model: Model, type_id: str, spec: dict[str, Any]) -> tuple[Model, dict[str, Any]]:
    built = build(type_id, spec, model)
    return fragment_merge.merge_fragment(model, built["fragment"]), built


def series(res: dict[str, Any], sheet: str, name: str) -> list[float]:
    return [float(r[name]) for r in res["outputs"]["series"][sheet]]


def bundle(model: Model, res: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"model": model, "result": res, "options": {"buildVersion": 5, **(options or {})}, "scenario": SCENARIO}  # the server stamps it on every stored run
