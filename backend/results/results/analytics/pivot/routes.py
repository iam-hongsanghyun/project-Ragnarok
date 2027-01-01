"""``POST /api/runs/{name}/pivot``: pivot table of any component attribute of a stored run (the pivot card's configuration)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..stored_run import stored_run
from . import pivot

router = APIRouter(tags=["results-derived"])


class _Body(BaseModel):
    """A request: a field it has not got is refused, as a misspelt one would be passed over."""

    model_config = ConfigDict(extra="forbid")


class PivotFilterBody(_Body):
    """One filter of a pivot: ``component`` keeps components by an attribute, ``value`` keeps snapshot values by a threshold."""

    scope: str
    field: str = ""
    op: str
    values: list[str] | None = None
    value: float | None = None


class PivotBody(_Body):
    """Body of ``POST /api/runs/{name}/pivot``: the configuration of the screen's pivot card, under the same names."""

    sheet: str
    valueAttribute: str = ""
    valueAttributes: list[str] = []
    groupBy: list[str] = []
    filters: list[PivotFilterBody] = []
    aggregate: str = "sum"
    chartType: str = "line"
    timeframe: str = "hourly"
    scatterYAttribute: str | None = None
    startIndex: int = Field(0, ge=0)
    endIndex: int | None = Field(None, ge=0)
    period: int | None = None


@router.post("/api/runs/{name}/pivot")
def post_run_pivot(name: str, body: PivotBody) -> dict[str, Any]:
    """Pivot table of a stored run: any attribute of a component, grouped, filtered and aggregated, as the pivot card shows it.

    ``startIndex`` / ``endIndex`` (inclusive) cut the snapshots of the period; without them the whole run is used.
    The reply's table depends on ``chartType``: ``rows`` + ``series`` (line, area, bar, daily-profile), ``items``
    (donut), ``labels`` + ``series`` (grouped-bar, hbar), ``points`` (scatter), ``series`` with ranked ``values``
    (duration). 400 names an unknown component, attribute or option; 404 a run without the needed output.
    """
    bundle = stored_run._bundle(name)
    spec = pivot.PivotSpec(
        sheet=body.sheet, values=body.valueAttributes or [v for v in [body.valueAttribute] if v], group_by=body.groupBy,
        filters=[f.model_dump() for f in body.filters], aggregate=body.aggregate, chart_type=body.chartType,
        timeframe=body.timeframe, scatter_y=body.scatterYAttribute, start=body.startIndex, end=body.endIndex,
    )
    try:
        table = pivot.of_run(spec, bundle, body.period)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"run": name, "sheet": body.sheet, "chartType": body.chartType, "period": body.period, **table}
