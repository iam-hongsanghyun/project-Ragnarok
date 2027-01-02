"""What Flow declares (see :mod:`backend.app.hook_registry.module_hooks`): that it is one of the things Run can start."""
from __future__ import annotations

from backend.app.hook_registry.table import use

Inputs = use("hook_registry.Inputs")
mh = use("hook_registry.module_hooks")

MODULE = "flow"


def _problems(session_id: str) -> list[str]:
    """Why the Flow of the project cannot run: the check that its own run makes before it queues anything."""
    from . import engine, schema, store  # only when the list is asked for

    if not engine.model_store.load_full_model(session_id, static_only=True):
        return ["No model is loaded in this session."]
    if not store.has_saved_flow(session_id):
        return ["This project has no Flow yet. Build one in Run > Flow."]
    try:
        flow = store.load_flow(session_id)
        if not any(node["kind"] == "solve" for node in flow["nodes"]):
            return [f"The Flow {flow['name']!r} has no box that solves. Add a solve box in Run > Flow."]
        engine.execute_flow(session_id, flow, dry_run=True)  # on a copy of its own: nothing is queued or saved
    except schema.FlowValidationError as exc:
        return [str(exc)]
    return []


mh.register("run_choice", "flow", lambda: [
    mh.RunChoice("flow", "what", "Flow", "Several solves in order, as the boxes of the project's Flow say. What is solved already is not solved again.",
                 place="Run > Flow", item="Flow", way="flow", entry="run-flow", check=_problems,
                 alone="The boxes of the Flow hold the conditions of each solve.",
                 notes=("A box that needs a result of another waits for it: run the Flow again when that solve is done.",),
                 without={
                     "dryRun": "Use Dry Run on the page of the Flow (Run > Flow).",
                     "forceLp": "How each box is solved is set in the box.",
                     "exportLp": "It solves several problems in turn, so there is no single LP file.",
                     "queueNext": "The Flow puts its solves into the queue itself.",
                     "scenario": "A scenario holds the settings of one run, and a Flow has several.",
                 }),
], module=MODULE, order=90)
mh.register("inputs", "flow", lambda: [
    Inputs("Flow", sheets={"RAGNAROK_Assumptions": ("key",)}),
], module=MODULE)
