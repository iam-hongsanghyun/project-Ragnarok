"""The potentials a session has uploaded, with their hourly availability.

``<data root>/siting_potentials/<session>/<id>/`` holds ``meta.json``, the file as it came, ``availability.parquet`` (from the user) and ``weather.parquet``. The files stay
on this installation, like the datasets of Screening. What the user states about a potential (the plan) is a setting of the project, under ``ui:siting:plan:<id>``.
"""
from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ...core.session import model_store
from ...core.settings.data_root import data_root
from ..screening import datasets as ds
from . import potential
from .plan import Plan, Series
from .potential import Mapping, PotentialError, Source

ACTIVE_KEY = "ui:siting:potential"
OWN, WEATHER = "availability", "weather"


def plan_key(potential_id: str) -> str:
    """The setting of the project that holds the plan of a potential."""
    return f"ui:siting:plan:{potential_id}"


def _folder(session: str, potential_id: str = "") -> Path:
    if not ds._is_safe(session) or (potential_id and not ds._is_safe(potential_id)):
        raise PotentialError("That is no session or potential.")
    root = data_root() / "siting_potentials" / session
    return root / potential_id if potential_id else root


def _write(folder: Path, meta: dict[str, Any]) -> dict[str, Any]:
    (folder / "meta.json").write_text(json.dumps(meta, default=str), encoding="utf-8")
    return meta


def save(session: str, data: bytes, filename: str, name: str = "", made_from: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep an uploaded file; it has to be readable. Returns its meta.

    Raises:
        PotentialError: the file cannot be read.
    """
    if not data:
        raise PotentialError(f"{filename or 'The file'} is empty.")
    potential_id = f"sp_{uuid.uuid4().hex[:10]}"
    folder = _folder(session, potential_id)
    folder.mkdir(parents=True)
    try:
        path = folder / f"source{Path(filename).suffix.lower()}"
        path.write_bytes(data)
        source = potential.read(path, filename)
        return _write(folder, {"id": potential_id, "name": name.strip() or Path(filename).stem, "filename": filename, "createdAt": datetime.now(UTC).isoformat(timespec="seconds"),
                               "kind": "points" if source.shapes is None and not source.layers else "map", "layers": source.layers, "bytes": len(data), "madeFrom": made_from})
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def get(session: str, potential_id: str) -> dict[str, Any]:
    """The meta of a potential.

    Raises:
        KeyError: it is not on this installation.
    """
    path = _folder(session, potential_id) / "meta.json"
    if not potential_id or not path.exists():
        raise KeyError(f"The file of potential {potential_id!r} is not on this installation. Upload it again; plants that were added from it stay in the model.")
    return json.loads(path.read_text(encoding="utf-8"))


def listed(session: str) -> list[dict[str, Any]]:
    """Every potential of the session, newest first."""
    root = _folder(session)
    metas = [json.loads(p.read_text(encoding="utf-8")) for p in root.glob("*/meta.json")] if root.exists() else []
    return sorted(metas, key=lambda m: str(m["createdAt"]), reverse=True)


def delete(session: str, potential_id: str) -> None:
    """Remove the files of a potential. Raises ``KeyError`` where there is none."""
    get(session, potential_id)
    shutil.rmtree(_folder(session, potential_id))


@lru_cache(maxsize=4)
def _read(path: Path, _changed: int, filename: str, layer: str, crs: str) -> Source:
    return potential.read(path, filename, layer, crs)


def source(session: str, potential_id: str, mapping: Mapping) -> Source:
    """The file, read with the layer and the coordinate system of the mapping."""
    meta = get(session, potential_id)
    path = next(_folder(session, potential_id).glob("source.*"))
    return _read(path, path.stat().st_mtime_ns, meta["filename"], mapping.layer, mapping.crs)


def save_own_series(session: str, potential_id: str, data: bytes, filename: str, layout: str, timezone: str) -> dict[str, Any]:
    """Keep the user's hourly availability (0-1). Blank values stay blank; the alignment looks for another hour.

    Raises:
        PotentialError: the file has no readable times, or a value outside 0-1.
    """
    meta = get(session, potential_id)
    try:
        frame, report = ds._to_wide(ds.read_table(data, filename), layout, timezone, "sites")
    except ds.DatasetError as exc:
        raise PotentialError(str(exc)) from exc
    values = frame.to_numpy(float)
    low, high = np.nanmin(values, axis=0, initial=np.inf), np.nanmax(values, axis=0, initial=-np.inf)
    if bad := [f"{c} ({a:g} to {b:g})" for c, a, b in zip(frame.columns, low, high) if a < -ds.CF_TOLERANCE or b > 1 + ds.CF_TOLERANCE]:
        raise PotentialError(f"An availability must be 0 to 1. Outside: {', '.join(bad[:6])}{' ...' if len(bad) > 6 else ''}." + (" Percent? Divide by 100." if np.nanmax(high) <= 100 else ""))
    keep_series(session, potential_id, OWN, frame.clip(0, 1))
    notes = [f"{report['timestamps']['unparseable']} row(s) with a time that cannot be read were left out."] if report["timestamps"]["unparseable"] else []
    notes += [f"{report['duplicates']['count']} time(s) came more than once and were averaged."] if report["duplicates"]["count"] else []
    notes += [f"{report['nonNumericValues']} value(s) are no numbers and count as blank."] if report["nonNumericValues"] else []
    meta[OWN] = {"filename": filename, "series": frame.shape[1], "steps": len(frame), "start": str(frame.index[0]) if len(frame) else "", "end": str(frame.index[-1]) if len(frame) else "",
                 "timezone": timezone, "notes": notes}
    return _write(_folder(session, potential_id), meta)


def keep_series(session: str, potential_id: str, kind: str, frame: pd.DataFrame) -> None:
    """Write series (UTC index) beside the potential."""
    frame.columns = [str(c) for c in frame.columns]
    frame.to_parquet(_folder(session, potential_id) / f"{kind}.parquet")


def note(session: str, potential_id: str, **facts: Any) -> dict[str, Any]:
    """Add facts to the meta; ``None`` takes one out, with its series."""
    meta = get(session, potential_id)
    for key, value in facts.items():
        if value is None:
            meta.pop(key, None)
            (_folder(session, potential_id) / f"{key}.parquet").unlink(missing_ok=True)
        else:
            meta[key] = value
    return _write(_folder(session, potential_id), meta)


def series(session: str, potential_id: str) -> Series:
    """The hourly availability that is stored with a potential."""
    meta, folder = get(session, potential_id), _folder(session, potential_id)

    def frame(kind: str) -> pd.DataFrame | None:
        path = folder / f"{kind}.parquet"
        return pd.read_parquet(path) if kind in meta and path.exists() else None

    return Series(frame(OWN), frame(WEATHER), (meta.get(WEATHER) or {}).get("places", {}))


def stored_plan(session: str, potential_id: str) -> Plan | None:
    """The plan the project holds for a potential; ``None``: there is none, or it is of another version."""
    try:
        return Plan.model_validate_json((model_store.get_app_state(session) or {}).get(plan_key(potential_id)) or "")
    except ValueError:
        return None


def keep_plan(session: str, potential_id: str, plan: Plan) -> None:
    """Write the plan into the project and make the potential the one on the screen."""
    model_store.set_app_state(session, {plan_key(potential_id): plan.model_dump_json(by_alias=True), ACTIVE_KEY: json.dumps(potential_id)}, replace=False)


def first_plan(session: str, potential_id: str) -> Plan:
    """A plan with nothing in it but the columns that fit by name."""
    try:
        found = source(session, potential_id, Mapping())
    except PotentialError:
        return Plan()
    return Plan(mapping=Mapping(**{k: v for k, v in potential.propose(found.columns).items() if found.shapes is None or k not in ("lat", "lon")}))
