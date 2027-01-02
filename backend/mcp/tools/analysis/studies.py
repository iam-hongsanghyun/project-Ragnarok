"""Study tools: the index and the reader of the studies.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``describe_studies``  - every study with the option that enables it, the result key it writes and what it needs.
* ``get_study_result``  - one study's result of a stored run (``GET /api/runs/{name}/analytics`` or, for a pathway
  period, ``/period/{period}?fields=``), with long lists capped and a truncation notice.

Studies are module hooks (kind ``study``) and a few core run modes. They are switched on by options of a normal
``submit_solve`` and their results land as keys of the run payload, so there is no tool per study. Each module states its own studies
in its ``hooks.py``; this file reads them from the register of the modules (:mod:`backend.module_register`), and
``backend/tests/mcp/test_mcp_coverage.py`` fails when a study hook writes a block of the result that no module states.
"""
from __future__ import annotations

from typing import Any

from backend import module_register
from backend.mcp.catalogue import declare_areas
from backend.mcp.experimental import experimental_study_ids, is_experimental_enabled
from backend.mcp.server import _RO, get_client, mcp

from ..results.results import ROW_CAP, cap_lists

#: Every result a run can carry, as its module states it (``study_index``, docs/module-register.md). A module that is not there has none here.
STUDIES: tuple[dict[str, Any], ...] = tuple({"id": name, **study} for name, study in module_register.load()["studies"].items())
_BY_ID = {s["id"]: s for s in STUDIES}


@mcp.tool(
    annotations=_RO,
    description=(
        "Index of the studies a solve can carry: per study its id, the options.* key that enables it, "
        "the result key(s) it writes into the run payload and how to turn it on. Studies are run options of submit_solve, not separate calls; describe_run_options(key='options.<key>') lists every field of an option, "
        "get_study_result(run, study) reads one study's result. optional 'study' narrows to one id. "
        f"Studies: {'; '.join(study['title'] for study in STUDIES)}."
    ),
)
async def describe_studies(study: str | None = None) -> Any:
    if study is not None:
        if study not in _BY_ID:
            return {"error": f'unknown study "{study}"; valid: {", ".join(_BY_ID)}.'}
        rows = [_BY_ID[study]]
    else:
        rows = list(STUDIES)
    exp_ids = experimental_study_ids()
    marks: dict[str, Any] = {"experimental": True}
    if not await is_experimental_enabled(get_client()):
        marks["off"] = "refused while Experimental functions are off in Settings > Project defaults"
    return {
        "studies": [
            {
                **{k: v for k, v in s.items() if k not in ("hook", "backend")},
                **(marks if s["id"] in exp_ids else {}),
            }
            for s in rows
        ],
        "howTo": "Enable with submit_solve(options={...}); then get_study_result(run_name, study). describe_run_options(key='options.<key>') has every field.",
    }


@mcp.tool(
    annotations=_RO,
    description=(
        "Read one study's result of a stored run, such as the loss of load or the supply reliability, without the rest of the analytics payload: study is an id from describe_studies (adequacy, reserves, outage-mc, elcc, lmp-decomposition, merchant, ppa, "
        "company-finance, fuel-costs, stochastic, ...). Returns {study, resultKeys, ran, result}; ran=false (with how to enable it) when the run did not carry that study. period reads one investment period of a "
        "pathway run. Lists longer than max_rows (default 100) are cut to their head and named in 'truncated' with their full length; raise max_rows or read the run series for more."
    ),
)
async def get_study_result(run_name: str, study: str, period: int | None = None, max_rows: int = ROW_CAP) -> Any:
    spec = _BY_ID.get(study)
    if spec is None:
        return {"error": f'unknown study "{study}"; valid: {", ".join(_BY_ID)}.'}
    keys: list[str] = spec["resultKeys"]
    client = get_client()
    if period is not None:
        res = await client.get_run_period(run_name, period, fields=",".join(keys))
        payload = res.get("result") or {}
    else:
        payload = (await client.get_analytics(run_name)).get("result") or {}
    found = {k: payload.get(k) for k in keys if payload.get(k) is not None}
    if not found:
        return {"study": study, "resultKeys": keys, "ran": False, "enable": spec["enable"],
                "hint": "The run carries no result for this study; enable it and solve again (describe_studies). Where it was on, the notes of the run say why it has none (get_analytics, narrative)."}
    cut: list[str] = []
    out: dict[str, Any] = {"study": study, "run": run_name, "resultKeys": keys, "ran": True,
                           "result": cap_lists(found, max(1, int(max_rows)), "", cut)}
    if cut:
        out["truncated"] = f"{len(cut)} list(s) cut to {max(1, int(max_rows))} items: {'; '.join(cut)}. Raise max_rows for more."
    return out


# Tool areas (see catalogue.py).
declare_areas({
    "describe_studies": "studies",
    "get_study_result": "studies",
})
