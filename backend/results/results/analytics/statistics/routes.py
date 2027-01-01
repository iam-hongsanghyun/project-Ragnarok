"""``POST /api/statistics/query``: one ``n.statistics`` metric with PyPSA's own parameters, on a stored run."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from backend.app.hook_registry.table import use

limits = use("project_settings.limits")
run_store = use("history.run_store")

router = APIRouter(tags=["optimise"])


class _Body(BaseModel):
    """A request: a field it has not got is refused, as a misspelt one would be passed over."""

    model_config = ConfigDict(extra="forbid")


class StatisticsRequest(_Body):
    runName: str
    metric: str = "energy_balance"
    groupby: list[str] | None = None
    busCarrier: list[str] | None = None
    aggregateTime: str | bool | None = None  # None: PyPSA's own default of the metric
    atPort: bool = False
    niceNames: bool = False
    dropZero: bool = True
    components: list[str] | None = None
    carrier: list[str] | None = None
    roundDigits: int | None = None


@router.post("/api/statistics/query")
def statistics_query(req: StatisticsRequest) -> dict[str, Any]:
    """One ``n.statistics`` metric with PyPSA's own parameters, on a stored run."""
    network_from_outputs = use("results_engine.network_from_outputs")
    run_statistic = use("results_engine.run_statistic")

    bundle = run_store.get_run(req.runName)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Run {req.runName!r} not found.")
    result = bundle.get("result") or {}
    try:
        network = network_from_outputs(
            bundle.get("model") or {}, bundle.get("scenario") or {}, bundle.get("options") or {},
            result.get("outputs") or {},
        )
        return run_statistic(
            network,
            req.metric,
            groupby=req.groupby,
            bus_carrier=req.busCarrier,
            aggregate_time=req.aggregateTime,
            at_port=req.atPort,
            nice_names=req.niceNames,
            drop_zero=req.dropZero,
            components=req.components,
            carrier=req.carrier,
            round_digits=req.roundDigits,
            max_times=limits.of_request("limitStatisticsTimes"),
        )
    except HTTPException:
        raise
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc.args[0] if isinstance(exc, KeyError) and exc.args else exc)) from exc
