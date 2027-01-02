"""What a page may ask for while it edits a case of a Flow.

The window of a case shows the pages of the app on a copy of the project (a session of its own, ``model_store.PLACE_PREFIX``). Every request from there carries the copy
in ``X-Ragnarok-Session``. :func:`refuse_outside`, a dependency of the whole app, holds it to that copy: a request that names another session, or that leaves it out where
the route would then take the project, is refused before the route runs. The same for what belongs to the project or to the installation and not to a case (:data:`REFUSED`).
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from fastapi import HTTPException, Request

from . import model_store

#: The header is that of every request with a session in no other place.
HEADER = "x-ragnarok-session"
_SESSION_NAMES = ("sessionId", "session_id")
_RUN = "a run is started from the Flow, by the solve box below the case, or from the Run box of the project"
_OPEN = "it puts another model in the place of this one; open it in the project"
_INSTALLED = "it belongs to the installation of Ragnarok, not to a case"
_STORED = "stored runs belong to the project"
_FILES = "uploaded files are kept with the project, and a case uses those; add or remove them in the project"
#: Method and address (regular expressions) of what cannot be done in a case, with the reason. Everything else works on the copy.
REFUSED: tuple[tuple[str, str, str], ...] = (
    ("POST|DELETE", r"/api/queue(/.*)?", _RUN),
    ("POST|DELETE", r"/api/market/runs(/.*)?", _RUN),
    ("POST", r"/api/market/games(/[^/]+/(stop|continue))?", _RUN),
    ("DELETE", r"/api/market/games/[^/]+", _RUN),
    ("POST", r"/api/chain/runs/st-again", _RUN),
    ("POST", r"/api/pypsa-earth/(configure|build.*)", "it is a job of the installation that builds another model; do it in the project"),
    ("PUT|POST", r"/api/flow(/.*)?", "the Flow is changed in its own view, not inside one of its cases"),
    ("DELETE", r"/api/runs/[^/]+", _STORED),
    ("POST", r"/api/runs/[^/]+/(rename|promote)", _STORED),
    ("POST", r"/api/import/(project|project/load|result|netcdf|hdf5|pypsa-excel|pypsa-csv|matpower|pandapower)", _OPEN),
    ("POST", r"/api/import/location-model/[^/]+", _OPEN),
    ("POST", r"/api/import/starter-packs/.+", _OPEN),
    ("POST", r"/api/project-file(/build)?", _OPEN),
    ("POST", r"/api/examples/[^/]+/load", _OPEN),
    ("POST|DELETE", r"/api/siting/potentials(/[^/]+(/(files|availability))?)?", _FILES),
    ("POST", r"/api/siting/weather", _FILES),
    ("POST|DELETE", r"/api/screening/datasets(/[^/]+)?", _FILES),
    ("POST", r"/api/session/clear", "it empties the project; do it there"),
    ("PUT|DELETE", r"/api/import/secrets/[^/]+", _INSTALLED),
    ("POST|DELETE", r"/api/plugins/(install|[^/]+|[^/]+/files(/.*)?)", _INSTALLED),
    ("POST|DELETE", r"/api/session/frontend-plugins(/.*)?", "a plug-in is installed in the project; do it there"),
    ("POST|DELETE", r"/api/modules(/.*)?", _INSTALLED),
    ("POST", r"/api/backends/.+", _INSTALLED),
    ("POST|PUT", r"/api/data-folder(/pick)?", _INSTALLED),
    ("PUT", r"/api/session-folders", _INSTALLED),
    ("POST", r"/api/config/reload", _INSTALLED),
    ("DELETE", r"/api/log", _INSTALLED),
)


def is_place(session_id: str | None) -> bool:
    """True for the copy behind the window of a case."""
    return bool(session_id) and str(session_id).startswith(model_store.PLACE_PREFIX)


def reason_against(method: str, path: str) -> str | None:
    """Why this request cannot be made in a case, None where it can."""
    return next((why for methods, address, why in REFUSED if method in methods.split("|") and re.fullmatch(address, path)), None)


def _stated_by(route: Any) -> Iterator[tuple[str, Any]]:
    """The session names that the route takes outside its address, each with what it takes when the request leaves it out."""
    todo = [getattr(route, "dependant", None)]
    while todo:
        dependant = todo.pop()
        if dependant is None:
            continue
        todo.extend(dependant.dependencies)
        for param in (*dependant.query_params, *dependant.body_params):
            if param.name in _SESSION_NAMES:
                yield param.name, param.default
            fields = getattr(param.field_info.annotation, "model_fields", {})
            for name in _SESSION_NAMES:
                if name in fields:
                    yield name, fields[name].default


async def _named_in(request: Request) -> dict[str, Any]:
    """The sessions that the request itself names, in its query, its form or its body."""
    said = {k: v for k, v in request.query_params.items() if k in _SESSION_NAMES}
    kind = request.headers.get("content-type", "")
    if kind.startswith(("multipart/", "application/x-www-form-urlencoded")):
        said.update({k: v for k, v in (await request.form()).items() if k in _SESSION_NAMES})
    elif await request.body():
        try:
            body = await request.json()
        except ValueError:  # not JSON: a file, or the route itself says what is wrong with it
            body = None
        if isinstance(body, dict):
            said.update({k: v for k, v in body.items() if k in _SESSION_NAMES})
    return said


async def refuse_outside(request: Request) -> None:
    """Refuse a request of a case that would reach anything but the copy of that case. Other requests pass.

    Raises:
        HTTPException: 409 with what was asked for and why it is refused. Nothing was changed.
    """
    place = request.headers.get(HEADER)
    if not is_place(place):
        return
    path = request.scope.get("path", "")
    if why := reason_against(request.method, path):
        raise HTTPException(409, f"This cannot be done in a case: {why}. Nothing was changed.")
    said = await _named_in(request)
    left_out = [default for name, default in _stated_by(request.scope.get("route")) if name not in said and isinstance(default, str)]
    # the address of a climate risk route may name a portfolio of its own, which is no session of a project
    own = request.path_params.get("sid")
    others = [v for v in (*said.values(), *left_out) if v is not None and v != place] + ([own] if own and own != place and (own == "default" or model_store.has_model(own)) else [])
    if others:
        raise HTTPException(409, f"This page asked for the project ({request.method} {path}) while it edits a case. It was refused, and nothing was changed.")
