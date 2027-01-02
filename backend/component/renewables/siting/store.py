"""The potentials a session has uploaded, with their hourly availability.

``<data root>/siting_potentials/<session>/<id>/`` holds ``meta.json``, ``files/`` with the files as they came (a zip unpacked), ``availability.parquet`` (from the user) and ``weather.parquet``. The files stay
on this installation, like the datasets of :mod:`.screening`. What the user states about a potential (the plan) is a setting of the project, under ``ui:siting:plan:<id>``.
"""
from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import pandas as pd

from backend.app.hook_registry.table import use

from . import files, potential, tables
from .plan import Plan, Series
from .potential import Mapping, PotentialError, Source

model_store = use("session.model_store")
data_root = use("project_settings.data_root")

ACTIVE_KEY = "ui:siting:potential"
OWN, WEATHER = "availability", "weather"


def plan_key(potential_id: str) -> str:
    """The setting of the project that holds the plan of a potential."""
    return f"ui:siting:plan:{potential_id}"


def _folder(session: str, potential_id: str = "") -> Path:
    if not tables.is_safe(session) or (potential_id and not tables.is_safe(potential_id)):
        raise PotentialError("That is no session or potential.")
    root = data_root() / "siting_potentials" / model_store.files_session(session)
    return root / potential_id if potential_id else root


def _write(folder: Path, meta: dict[str, Any]) -> dict[str, Any]:
    (folder / "meta.json").write_text(json.dumps(meta, default=str), encoding="utf-8")
    return meta


def _put(folder: Path, chosen: list[tuple[str, BinaryIO]]) -> list[str]:
    """Write files into a folder without holding them in memory; returns their names there, those of a zip unpacked."""
    names: list[str] = []
    for filename, data in chosen:
        name = Path(filename.replace("\\", "/")).name
        if not name or name in (".", ".."):
            raise PotentialError("A file has no name.")
        with (folder / name).open("wb") as out:
            shutil.copyfileobj(data, out, 1 << 20)
        if (folder / name).stat().st_size == 0:
            raise PotentialError(f"{name} is empty.")
        names += files.unpack(folder, name) if name.lower().endswith(".zip") else [name]
    return list(dict.fromkeys(names))


def save(session: str, chosen: list[tuple[str, BinaryIO]], name: str = "", made_from: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep uploaded files that belong together; they have to be readable. Returns the meta.

    Raises:
        PotentialError: they cannot be read.
    """
    if not chosen:
        raise PotentialError("Choose a file.")
    potential_id = f"sp_{uuid.uuid4().hex[:10]}"
    folder = _folder(session, potential_id)
    (folder / "files").mkdir(parents=True)
    try:
        names = _put(folder / "files", chosen)
        found = potential.read(folder / "files", names)
        given = [Path(f).name for f, _ in chosen]
        main = next((g for g in given if Path(g).suffix.lower() not in files.SIDE), given[0])
        return _write(folder, {"id": potential_id, "name": name.strip() or Path(main).stem, "filename": main, "files": names, "createdAt": datetime.now(UTC).isoformat(timespec="seconds"),
                               "layers": found.layers, "madeFrom": made_from})
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def add_files(session: str, potential_id: str, chosen: list[tuple[str, BinaryIO]]) -> tuple[dict[str, Any], str]:
    """Put more files to a potential, such as a second raster. A file of the same name is replaced. Returns the meta, and the layer that was the only one before.

    Raises:
        PotentialError: the files cannot be read; then the potential stays as it was.
    """
    meta, folder = get(session, potential_id), _folder(session, potential_id)
    trial = folder / "trial"
    shutil.rmtree(trial, ignore_errors=True)
    shutil.copytree(folder / "files", trial)
    try:
        only = files.layers(folder / "files", meta["files"])
        names = list(dict.fromkeys([*meta["files"], *_put(trial, chosen)]))
        found = potential.read(trial, names)
        shutil.rmtree(folder / "files")
        trial.rename(folder / "files")
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    return _write(folder, {**meta, "files": names, "layers": found.layers}), only[0].name if len(only) == 1 else ""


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
def _read(folder: Path, _changed: tuple[int, ...], names: tuple[str, ...], layer: str, crs: str) -> Source:
    return potential.read(folder, list(names), layer, crs)


def source(session: str, potential_id: str, mapping: Mapping) -> Source:
    """The files, read with the layer and the coordinate system of the mapping."""
    meta, folder = get(session, potential_id), _folder(session, potential_id) / "files"
    names = tuple(meta["files"])
    stamp = tuple((folder / n).stat().st_mtime_ns for n in names)
    return _read(folder, stamp, names, mapping.layer, mapping.crs)


@lru_cache(maxsize=64)
def bands(address: str, _stamp: tuple[int, ...]) -> list[str]:
    """Names of the bands of a raster."""
    with files.opened(address) as data:
        return [d or f"Band {i}" for i, d in enumerate(data.descriptions, 1)]


def save_own_series(session: str, potential_id: str, data: bytes, filename: str, layout: str, timezone: str) -> dict[str, Any]:
    """Keep the user's hourly availability (0-1). Blank values stay blank; the alignment looks for another hour.

    Raises:
        PotentialError: the file has no readable times, or a value outside 0-1.
    """
    meta = get(session, potential_id)
    try:
        frame, report = tables.to_wide(tables.read_table(data, filename), layout, timezone, "sites")
    except tables.TableError as exc:
        raise PotentialError(str(exc)) from exc
    values = frame.to_numpy(float)
    low, high = np.nanmin(values, axis=0, initial=np.inf), np.nanmax(values, axis=0, initial=-np.inf)
    if bad := [f"{c} ({a:g} to {b:g})" for c, a, b in zip(frame.columns, low, high) if a < -tables.CF_TOLERANCE or b > 1 + tables.CF_TOLERANCE]:
        raise PotentialError(f"An availability must be 0 to 1. Outside: {', '.join(bad[:6])}{' ...' if len(bad) > 6 else ''}." + (" Percent? Divide by 100." if np.nanmax(high) <= 100 else ""))
    keep_series(session, potential_id, OWN, frame.clip(0, 1))
    notes = [f"{report['timestamps']['unparseable']} of {report['timestamps']['rowsRead']} row(s) have a time that cannot be read and were left out."] if report["timestamps"]["unparseable"] else []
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
    return Plan(mapping=Mapping(**{k: v for k, v in potential.propose(found.columns).items() if (found.shapes is None and found.raster is None) or k not in ("lat", "lon")}))
