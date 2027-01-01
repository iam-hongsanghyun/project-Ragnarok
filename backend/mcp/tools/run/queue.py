"""Queue tools: submit a solve, follow it, and manage the queue.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

Submitting a solve is GATED (minutes of compute): it goes to the queue (visible in the UI), and the tool waits for completion
and returns the resulting run's analytics.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

from .live import fields_of_run, load_into_controls


@mcp.tool(
    annotations=_RO,
    description="The solve queue: jobs with their status (staged/queued/running/done/error), solver, start / finish times and concurrency settings. A running job carries progress (phase: building | solving | crossover | results; method, iteration, error, MILP gap, fraction 0-1 = accuracy reached or rolling windows done, remainingSeconds for rolling; parts: the investment periods of a multi-year chain solved side by side, each with name, status waiting | running | done | error and its own progress, as many at once as set_queue_concurrency allows); a waiting or running one carries estimate (median seconds of similar stored runs, null without any). Use to watch a submitted solve.",
)
async def get_queue() -> Any:
    return await get_client().get_queue()


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False,
    ),
    description="Run / solve (optimise) the working model (submits to the queue, which the web UI shows for every session). scenario/options are the run config (carbon price, discount, solve mode…; every key: describe_run_options). A key left out comes from the project's own settings (get_run_settings, get_run_controls), not from the saved scenario marked active: run a saved one with submit_scenario. dryRun (options.dryRun, or the project's setting) builds and checks the run without solving or queueing it and returns status 'checked' with what was built, or the reason the run would fail; options.dryRun=false solves. A missing input, a word that is no choice of its option (the message names the choices), a name that a block or row of the options or the scenario does not have (the message lists its fields) or an overnight_cost without a discount_rate is refused before anything is queued, with the same message for a run, a dry run and validate_model; the message names all of them, of every module in use, at once. An experimental option (stated, or saved in the project) is refused by name with status 'disabled' while Experimental functions are off in Settings, in a dry run too. staged=true puts the run in the queue without starting it (the screen's 'Queue next Run'; no waiting); start it with rerun_queue_item. run_choice = {solve: id, with: [ids]} names the one thing the run solves and the conditions of that solve (ids and why one cannot be chosen: list_run_choices), and starts it through the way it has: the queue, the staged chain, the simulation of companies (answered with its run, to follow with get_market_run) or the project's Flow (the same as run_flow, and answered as it is); the last two read none of scenario and options. A run solves one thing: more than one named, or switched on in the project or the options without a run_choice, is refused; several in order are a Flow (save_flow, run_flow). With `with` exactly those are on for this run, without it those the project has on; the settings of each come from the project or from options. The project itself is not changed. Without run_choice the run is what scenario, options and project say. With wait=true, blocks up to timeout_s then returns the run's analytics; else returns the job id to poll via get_queue.",
)
async def submit_solve(
    scenario: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    wait: bool = True,
    timeout_s: int = 600,
    confirm: bool = False,
    staged: bool = False,
    run_choice: dict[str, Any] | None = None,
) -> Any:
    client = get_client()
    way = await _way_of(run_choice) if run_choice else "queue"
    if way in ("companies", "flow"):
        name = "The simulation of companies" if way == "companies" else "A Flow"
        if scenario or options or staged:
            return {"error": f"{name} reads neither scenario nor options and is not staged in the queue: leave them and staged out, or choose another solve."}
        if _needs_confirm(cheap=False) and not confirm:
            return _preview(f"Start: {name} (many solves).", {"run_choice": run_choice})
        return await (client.start_market_run("", {}) if way == "companies" else client.run_flow())
    if run_choice:
        options = {**(options or {}), "runChoice": run_choice}
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            "Put a run in the queue without starting it." if staged else "Submit a solve (minutes of compute).",
            {"scenario": scenario or {}, "options": options or {}, **({"staged": True} if staged else {})},
        )
    if staged:
        parked = await client.submit_solve(scenario, options, staged=True)
        if parked.get("dryRun"):
            return parked
        return {"status": "staged", "jobId": parked.get("id"), "queueStatus": parked.get("status"),
                "hint": "Not started. rerun_queue_item(jobId) starts it, delete_queue_item removes it."}
    return await follow_job(await client.submit_solve(scenario, options), wait=wait, timeout_s=timeout_s)


async def _way_of(run_choice: dict[str, Any]) -> str:
    """The way the choice is started by; a choice that is none is refused by the app, which names the valid ones."""
    listed = await get_client().list_run_choices(run_choice.get("solve"), run_choice.get("with"))
    return next((row["way"] for row in listed["what"] if row["id"] == listed["solve"]), "queue")  # none: the app says what to choose


async def follow_job(submitted: dict[str, Any], *, wait: bool, timeout_s: int) -> dict[str, Any]:
    """The outcome of a queued job (``submitted`` = the queue's answer), after it ends or after ``timeout_s`` seconds."""
    if submitted.get("dryRun"):  # built and checked, nothing to wait for
        return submitted
    client = get_client()
    job_id = submitted.get("id")
    if not wait:
        return {
            "status": "submitted",
            "jobId": job_id,
            "queueStatus": submitted.get("status"),
            "hint": "Poll get_queue for status; then get_analytics on the finished run.",
        }

    deadline = time.monotonic() + max(1, timeout_s)
    final: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        await asyncio.sleep(2.0)
        queue = await client.get_queue()
        job = next((j for j in queue.get("jobs", []) if j.get("id") == job_id), None)
        if job is None:
            continue
        if job.get("status") in ("done", "error", "cancelled"):
            final = job
            break

    if final is None:
        return {
            "status": "running",
            "jobId": job_id,
            "hint": f"Still solving after {timeout_s}s — poll get_queue, then get_analytics.",
        }
    if final.get("status") != "done":
        return {
            "status": final.get("status"),
            "jobId": job_id,
            "error": final.get("error"),
        }

    # The queue records the History name of the run THIS job stored. Fall back to
    # "newest run" only for a backend too old to report it — never when it says
    # the result failed to store, which would hand back another run's numbers.
    if "runName" in final:
        run_name = final.get("runName")
    else:
        run_name = _newest_run_name((await client.list_runs()).get("runs", []))
    if not run_name:
        return {
            "status": "done",
            "jobId": job_id,
            "note": "Solve finished but its result was not stored in History — check get_server_log.",
        }
    analytics = await client.get_analytics(run_name)
    return {
        "status": "done",
        "jobId": job_id,
        "runName": run_name,
        "analytics": analytics,
    }


def _newest_run_name(runs: list[dict[str, Any]]) -> str | None:
    """Best-effort newest run: sort by a timestamp field if present, else take
    the first (the list endpoint returns newest-first)."""
    if not runs:
        return None
    for key in ("savedAt", "createdAt", "finishedAt", "timestamp", "mtime"):
        if all(key in r for r in runs):
            runs = sorted(runs, key=lambda r: r[key], reverse=True)
            break
    top = runs[0]
    return top.get("name") or top.get("runName") or top.get("label")


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    description="Cancel or stop a queued or running solve (kill it) — a SAFETY action, never gated, so you can always stop a job you started. The queue row is kept (rerun_queue_item re-runs it); use delete_queue_item to remove it. item_id comes from get_queue.",
)
async def cancel_solve(item_id: str) -> Any:
    return await get_client().cancel_queue_item(item_id)


@mcp.tool(
    annotations=_MUT,
    description="Re-run a staged, finished or cancelled queue item in place — the SAME card flips back to queued and its retained model re-solves (no duplicate). Starts minutes of compute, so it is guarded. Refused by name when it uses an experimental function while Experimental functions are off in the open project. item_id from get_queue.",
)
async def rerun_queue_item(item_id: str, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Re-run queue item {item_id} (starts a solve).", {"itemId": item_id})
    return await client.rerun_queue_item(item_id)


@mcp.tool(
    annotations=_MUT,
    description="Delete a queue item and its retained model payload (prune the queue). Does NOT delete History entries from completed runs — use delete_run for those. item_id from get_queue.",
)
async def delete_queue_item(item_id: str, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Delete queue item {item_id} and its payload.", {"itemId": item_id})
    return await client.delete_queue_item(item_id)


@mcp.tool(
    annotations=_MUT,
    description="Set the maximum number of concurrent solves (1 = serial). Clamped to the machine's CPU count. Lowering it never kills running jobs. Raise it to push your own queued work through faster.",
)
async def set_queue_concurrency(value: int, confirm: bool = False) -> Any:
    client = get_client()
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set solve concurrency to {value}.", {"value": value})
    return await client.set_queue_concurrency(value)


@mcp.tool(
    annotations=_MUT,
    description="Load a queue item's model snapshot back into the working model (to tweak and re-run as a new entry); returns the scenario and run options it was queued with. Replaces the working model. restore_controls=true also makes that run's window, carbon price, constraints and run modes the live run controls (as the screen does), so the next submit_solve repeats them; without it the controls of the model before stay. Re-call with confirm=true to apply.",
)
async def load_queue_item(item_id: str, confirm: bool = False, restore_controls: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Load queue item {item_id!r} into the working model (replaces it).", {"item_id": item_id, **({"restore_controls": True} if restore_controls else {})})
    out = await get_client().import_queue_item(item_id)
    if restore_controls:
        out = {**out, "controls": await load_into_controls(fields_of_run(out.get("scenario"), out.get("options")))}
    return out


# Tool areas (see catalogue.py).
declare_areas({
    "get_queue": "run",
    "submit_solve": "run",
    "cancel_solve": "run",
    "rerun_queue_item": "run",
    "delete_queue_item": "run",
    "set_queue_concurrency": "run",
    "load_queue_item": "run",
})
