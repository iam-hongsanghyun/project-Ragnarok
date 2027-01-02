"""``/api/flow/modules`` and ``/api/flow/cases`` — the modules of a Flow and their cases (``docs/plan-flow-cases.md``).

Every change works on the Flow of the project and saves it. With ``flow`` in the request it works on that one, saves nothing and answers with the new one:
so a window with *Save* and *Cancel* can hold its own until it is saved.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query

from backend.app.hook_registry.table import use

from . import boxes, engine, modules, place, schema, store
from .bodies import Body, said

model_store = use("session.model_store")

router = APIRouter()
Refs = list[dict[str, Any] | str] | Literal["all"]


class DraftBody(Body):
    sessionId: str = "default"
    flow: dict[str, Any] | None = None


class AddModuleBody(DraftBody):
    module: str
    under: list[str] | Literal["all"] | None = None
    name: str | None = None
    solves: str | None = None
    into: str | None = None


class CaseBody(DraftBody):
    groupId: str | None = None


class AddCaseBody(CaseBody):
    name: str | None = None
    copyOf: str | None = None
    under: list[str] | Literal["all"] | None = None


class OneCaseBody(CaseBody):
    caseId: str


class ChangeCaseBody(OneCaseBody):
    caseId: str = ""  # blank: the case that the addresses of ``values`` name
    name: str | None = None
    under: list[str] | Literal["all"] | None = None
    takeBack: Refs | None = None
    keep: bool | None = None
    changes: list[dict[str, Any]] | None = None
    values: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    reset: list[str] | None = None


class PlaceBody(OneCaseBody):
    place: str


class OnePlaceBody(Body):
    sessionId: str = "default"
    place: str


class CompareBody(CaseBody):
    all: bool = False


def _flow(body: DraftBody) -> dict[str, Any]:
    return schema.normalize_flow(body.flow) if body.flow is not None else store.load_flow(body.sessionId)


def _answer(body: DraftBody, flow: dict[str, Any], **more: Any) -> dict[str, Any]:
    """The new Flow with its plan; saved, where it is the Flow of the project."""
    draft = body.flow is not None
    plan = engine.plan_flow(flow, assumptions=engine.load_session_assumptions(body.sessionId), session_id=body.sessionId)
    return {"saved": not draft, "flow": flow if draft else store.save_flow(body.sessionId, flow), "plan": plan, **more}


@router.get("/modules")
def get_modules(session_id: str = Query("default"), search: str = Query("")) -> dict[str, Any]:
    """Every function that takes something in, from the register of the modules, and what a solve box can solve. Without the experimental ones while their switch is off. ``search``: only those whose name, pages or place in the menus have every word of it."""
    state = model_store.get_app_state(session_id)
    return {"modules": boxes.listing(state, search), "solveChoices": modules.solve_choices(state)}


@router.post("/modules")
@said()
def add_module(body: AddModuleBody) -> dict[str, Any]:
    """Put a module into the Flow as a box with one case that follows the project, and a solve box below it (``solves``: what it solves)."""
    state = model_store.get_app_state(body.sessionId)
    module = modules.named(body.module, state)
    solves = modules.solve_named(body.solves, state) if body.solves else None
    flow, box, case = boxes.add_module(_flow(body), module, under=body.under, name=body.name, solves=solves, into=body.into)
    return _answer(body, flow, groupId=box["id"], caseId=case["id"])


@router.post("/cases/add")
@said()
def add_case(body: AddCaseBody) -> dict[str, Any]:
    """A case that follows the project, or a copy of another one with its differences."""
    flow, box, case = boxes.add_case(_flow(body), body.groupId, name=body.name, copy_of=body.copyOf, under=body.under)
    return _answer(body, flow, groupId=box["id"], caseId=case["id"])


@router.post("/cases/change")
@said()
def change_case(body: ChangeCaseBody) -> dict[str, Any]:
    """Change what a case holds, take differences back, keep the values of now or release them, or hang it under more boxes."""
    flow, box, case = boxes.change_case(body.sessionId, _flow(body), body.groupId, body.caseId, name=body.name, changes=body.changes, values=body.values, settings=body.settings,
                                        reset=body.reset, take_back=body.takeBack, keep=body.keep)
    if body.under:
        flow = boxes.hang_under(flow, box, case, body.under)
    return _answer(body, flow, groupId=box, caseId=case)


@router.post("/cases/delete")
@said()
def delete_case(body: OneCaseBody) -> dict[str, Any]:
    """Take a case out of the Flow, with every box below it; ``removed`` names them. The project stays as it is."""
    flow, removed = boxes.delete_case(_flow(body), body.groupId, body.caseId)
    return _answer(body, flow, removed=removed)


@router.post("/cases/compare")
@said()
def compare_cases(body: CompareBody) -> dict[str, Any]:
    """The inputs of a module as rows, the project and each case beside each other: what differs, or with ``all`` everything the module has."""
    return boxes.compare(body.sessionId, _flow(body), body.groupId, everything=body.all)


@router.post("/cases/place/open")
@said()
def open_place(body: OneCaseBody) -> dict[str, Any]:
    """A copy of the project with the case on it, for the pages of the module to read and write (``place.py``)."""
    return place.open_case(body.sessionId, _flow(body), body.groupId, body.caseId)


@router.post("/cases/place/begin")
@said()
def begin_place(body: OnePlaceBody) -> dict[str, Any]:
    """The pages are open there: from now on what is written is an edit."""
    place.begin(body.place)
    return {"begun": True}


@router.post("/cases/place/collect")
@said()
def collect_place(body: PlaceBody) -> dict[str, Any]:
    """What was edited there goes into the case of the Flow."""
    return _answer(body, place.collect(body.sessionId, _flow(body), body.groupId, body.caseId, body.place))


@router.post("/cases/place/close")
def close_place(body: OnePlaceBody) -> dict[str, Any]:
    """Remove the copy."""
    place.close(body.place)
    return {"closed": True}


@router.post("/cases/apply")
@said()
def apply_case(body: OneCaseBody) -> dict[str, Any]:
    """Write the differences of one case into the project. Nothing else writes a case there."""
    flow = _flow(body)
    written = boxes.apply_to_project(body.sessionId, flow, body.groupId, body.caseId)
    return {"applied": written, "plan": engine.plan_flow(flow, assumptions=engine.load_session_assumptions(body.sessionId), session_id=body.sessionId)}
