"""PyPSA-native file formats and grid-model importers (P18, P41, P42, P43).

Everything here goes through PyPSA's own importers/exporters so a format change
in PyPSA never has to be re-implemented:

* Excel / CSV-folder import and export (``import_from_excel(engine="calamine")``,
  ``import_from_csv_folder``, ``export_to_excel``, ``export_to_csv_folder``).
* MATPOWER ``.m`` / ``.mat`` case files -> PYPOWER ``ppc`` dict ->
  ``import_from_pypower_ppc`` (a small parser; no extra dependency).
* pandapower nets via ``import_from_pandapower_net`` -- pandapower pins pandas~=2.3,
  so it runs in an isolated venv (``.venv-pandapower``) through a subprocess that
  dumps the net's tables; PyPSA's own importer maps them.
* netCDF export options: ``compression``, ``float32``, ``export_standard_types``.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pypsa

from backend.app.hook_registry.table import use

from . import pandapower_env

environ_for_other_python = use("env_file.environ_for_other_python")
BACKEND_DIR = use("paths.BACKEND_DIR")
network_to_model = use("network_engine.network_to_model")

# ── export options (P43) ─────────────────────────────────────────────────────


def netcdf_export_kwargs(options: dict[str, Any] | None) -> dict[str, Any]:
    """``export_to_netcdf`` keyword arguments from run/export ``options``.

    Option keys: ``exportStandardTypes`` (bool), ``netcdfFloat32`` (bool),
    ``netcdfCompression`` (``true`` -> zlib level 4 | int 1-9 -> that zlib level |
    dict -> passed to xarray as the per-variable encoding, e.g.
    ``{"zlib": true, "complevel": 5}``; false/absent -> none).
    """
    options = options or {}
    kwargs: dict[str, Any] = {}
    if options.get("exportStandardTypes"):
        kwargs["export_standard_types"] = True
    if options.get("netcdfFloat32"):
        kwargs["float32"] = True
    comp = options.get("netcdfCompression")
    if isinstance(comp, dict) and comp:
        kwargs["compression"] = dict(comp)
    elif isinstance(comp, bool) and comp:
        kwargs["compression"] = {"zlib": True, "complevel": 4}
    elif isinstance(comp, (int, float)) and not isinstance(comp, bool) and comp > 0:
        kwargs["compression"] = {"zlib": True, "complevel": int(min(max(comp, 1), 9))}
    return kwargs


def export_network_bytes(
    network: pypsa.Network, fmt: str, options: dict[str, Any] | None = None
) -> tuple[bytes, str, str]:
    """Serialise ``network`` -> ``(bytes, media_type, filename)``.

    ``fmt`` is ``netcdf`` | ``hdf5`` | ``excel`` | ``csv`` (zip of a CSV folder).
    """
    options = options or {}
    std = bool(options.get("exportStandardTypes"))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        if fmt == "netcdf":
            path = base / "network.nc"
            network.export_to_netcdf(str(path), **netcdf_export_kwargs(options))
            return path.read_bytes(), "application/x-netcdf", "ragnarok_network.nc"
        if fmt == "hdf5":
            path = base / "network.h5"
            network.export_to_hdf5(str(path), export_standard_types=std)
            return path.read_bytes(), "application/x-hdf5", "ragnarok_network.h5"
        if fmt == "excel":
            path = base / "network.xlsx"
            network.export_to_excel(str(path), export_standard_types=std)
            return (
                path.read_bytes(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "ragnarok_pypsa_network.xlsx",
            )
        if fmt == "csv":
            folder = base / "csv"
            folder.mkdir()
            network.export_to_csv_folder(str(folder), export_standard_types=std)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in sorted(folder.rglob("*")):
                    if f.is_file():
                        zf.write(f, f.relative_to(folder).as_posix())
            return buf.getvalue(), "application/zip", "ragnarok_pypsa_csv.zip"
    raise ValueError(f"unknown export format {fmt!r}; expected netcdf | hdf5 | excel | csv")


# ── PyPSA-native imports (P41) ────────────────────────────────────────────────


def network_from_excel(data: bytes, *, skip_time: bool = False, engine: str = "calamine") -> pypsa.Network:
    """``Network.import_from_excel`` on an uploaded ``.xlsx`` (calamine reader)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "network.xlsx"
        path.write_bytes(data)
        n = pypsa.Network()
        n.import_from_excel(str(path), skip_time=skip_time, engine=engine)
    return n


def network_from_csv_zip(data: bytes, *, skip_time: bool = False) -> pypsa.Network:
    """``Network.import_from_csv_folder`` on a zip of a PyPSA CSV folder.

    The CSVs may sit at the zip root or inside one top-level folder.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for member in zf.namelist():
                target = (root / member).resolve()
                if root.resolve() not in target.parents and target != root.resolve():
                    raise ValueError(f"unsafe path in zip: {member}")
            zf.extractall(root)
        folder = root
        if not (folder / "buses.csv").exists() and not (folder / "network.csv").exists():
            subs = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith("__")]
            for sub in subs:
                if (sub / "buses.csv").exists() or (sub / "network.csv").exists():
                    folder = sub
                    break
        n = pypsa.Network()
        n.import_from_csv_folder(str(folder), skip_time=skip_time)
    return n


# ── MATPOWER / PYPOWER (P42) ──────────────────────────────────────────────────

_MPC_FIELDS = ("baseMVA", "bus", "gen", "branch", "gencost")


def _parse_matrix(body: str) -> np.ndarray:
    rows: list[list[float]] = []
    for raw in body.replace("\r", "").split("\n"):
        line = raw.split("%", 1)[0].strip()
        for chunk in line.split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            vals = [float(tok) for tok in re.split(r"[\s,]+", chunk) if tok]
            if vals:
                rows.append(vals)
    if not rows:
        return np.zeros((0, 0))
    width = max(len(r) for r in rows)
    out = np.full((len(rows), width), np.nan)
    for i, r in enumerate(rows):
        out[i, : len(r)] = r
    return out


def parse_matpower_m(text: str) -> dict[str, Any]:
    """Parse a MATPOWER ``.m`` case (``mpc.baseMVA`` / ``bus`` / ``gen`` / ``branch`` / ``gencost``)."""
    ppc: dict[str, Any] = {}
    m = re.search(r"mpc\.baseMVA\s*=\s*([-+0-9.eE]+)\s*;", text)
    if not m:
        raise ValueError("not a MATPOWER case: mpc.baseMVA not found")
    ppc["baseMVA"] = float(m.group(1))
    v = re.search(r"mpc\.version\s*=\s*['\"]?(\w+)['\"]?\s*;", text)
    ppc["version"] = v.group(1) if v else "2"
    for field in ("bus", "gen", "branch", "gencost"):
        mm = re.search(rf"mpc\.{field}\s*=\s*\[(.*?)\]\s*;", text, flags=re.S)
        if mm:
            ppc[field] = _parse_matrix(mm.group(1))
    missing = [f for f in ("bus", "gen", "branch") if f not in ppc]
    if missing:
        raise ValueError(f"MATPOWER case is missing mpc.{', mpc.'.join(missing)}")
    return ppc


def load_matpower_mat(data: bytes) -> dict[str, Any]:
    """Read a MATPOWER ``.mat`` file (struct ``mpc`` or top-level matrices)."""
    from scipy.io import loadmat

    mat = loadmat(io.BytesIO(data), squeeze_me=True, struct_as_record=False)
    src: Any = mat.get("mpc")
    ppc: dict[str, Any] = {}
    for field in _MPC_FIELDS:
        val = getattr(src, field, None) if src is not None else mat.get(field)
        if val is not None:
            ppc[field] = float(val) if field == "baseMVA" else np.atleast_2d(np.asarray(val, dtype=float))
    if "baseMVA" not in ppc or any(f not in ppc for f in ("bus", "gen", "branch")):
        raise ValueError("MAT file has no MATPOWER case (need mpc.baseMVA, bus, gen, branch)")
    ver = getattr(src, "version", None) if src is not None else mat.get("version")
    ppc["version"] = str(ver) if ver is not None else "2"
    return ppc


def network_from_ppc(ppc: dict[str, Any], overwrite_zero_s_nom: float | None = None) -> pypsa.Network:
    """``Network.import_from_pypower_ppc`` -- PyPSA does the MATPOWER/PYPOWER mapping."""
    n = pypsa.Network()
    n.import_from_pypower_ppc(ppc, overwrite_zero_s_nom=overwrite_zero_s_nom)
    return n


def network_from_matpower(
    data: bytes, filename: str = "case.m", overwrite_zero_s_nom: float | None = None
) -> pypsa.Network:
    """MATPOWER ``.m`` or ``.mat`` bytes -> ``pypsa.Network`` via ``import_from_pypower_ppc``."""
    if filename.lower().endswith(".mat"):
        ppc = load_matpower_mat(data)
    else:
        ppc = parse_matpower_m(data.decode("utf-8", errors="replace"))
    for field, needed in (("bus", 13), ("gen", 10), ("branch", 13)):
        if (has := ppc[field].shape[1]) < needed:
            raise ValueError(f"mpc.{field} has {has} columns, and a MATPOWER case has at least {needed}.")
    gen = ppc["gen"]
    if gen.shape[1] < _GEN_COLUMNS:  # the last ones may be left out of a case, and are then 0 (MATPOWER, caseformat)
        ppc["gen"] = np.hstack([gen, np.zeros((len(gen), _GEN_COLUMNS - gen.shape[1]))])
    n = network_from_ppc(ppc, overwrite_zero_s_nom=overwrite_zero_s_nom)
    if notes := _matpower_notes(ppc, overwrite_zero_s_nom):
        n.meta = {**(n.meta or {}), "ragnarok_import_notes": notes}
    return n


#: Columns of ``mpc.gen`` that PyPSA's importer reads by position.
_GEN_COLUMNS = 21


def _matpower_notes(ppc: dict[str, Any], overwrite_zero_s_nom: float | None) -> list[str]:
    """What PyPSA's importer does not take over from this case."""
    notes = []
    if "gencost" in ppc:
        notes.append("The generator costs (mpc.gencost) are not read: enter marginal_cost of the generators.")
    if ppc["gen"][:, 9].any():
        notes.append("The minimum output of the generators (Pmin) is not read: enter p_min_pu.")
    if off := [f"G{i}" for i, row in enumerate(ppc["gen"]) if row[7] <= 0]:
        notes.append(f"Generators out of service in the case are in service here: {', '.join(off)}.")
    if off := [f"{int(row[0])}-{int(row[1])}" for row in ppc["branch"] if row[10] == 0]:
        notes.append(f"Branches out of service in the case are in service here: {', '.join(off)}.")
    if overwrite_zero_s_nom is None and (zero := [f"{int(row[0])}-{int(row[1])}" for row in ppc["branch"] if row[5] == 0]):
        notes.append(f"A rating of 0 is no limit in MATPOWER and no capacity in PyPSA: {', '.join(zero)}. Import again with a value for 'Overwrite zero s_nom', or enter s_nom.")
    return notes


_DUMP_SCRIPT = BACKEND_DIR / "scripts" / "pandapower_dump.py"
_PANDAPOWER_TIMEOUT_S = 120


def pandapower_python() -> Path | None:
    """Interpreter of the pandapower environment when it is ready, else ``None``.

    Never starts a build; see :mod:`backend.file.files.pypsa_io.pandapower_env`.
    """
    st = pandapower_env.status()
    return Path(st["python"]) if st["state"] == "ready" else None


def _net_from_dump(dump: dict[str, Any]) -> SimpleNamespace:
    """Rebuild the duck-typed pandapower net PyPSA's importer reads (DataFrames by table name)."""
    net = SimpleNamespace(f_hz=float(dump["f_hz"]), renamed={})
    for name, split in dump["tables"].items():
        df = pd.DataFrame(split["data"], columns=split["columns"])
        df = df.set_index("index")
        df.index.name = None
        if "name" in df.columns and name != "switch":
            # PyPSA indexes components by pandapower ``name``; many nets leave it null or
            # repeated (case9 loads), which PyPSA rejects. Fall back to "<table> <index>".
            names = df["name"].astype(object)
            blank = names.isna() | (names.astype(str).str.strip() == "")
            dup = names.duplicated(keep=False) & ~blank
            fallback = pd.Series([f"{name} {i}" for i in df.index], index=df.index, dtype=object)
            df["name"] = names.where(~(blank | dup), fallback)
            if (blank | dup).any():
                net.renamed[name] = int((blank | dup).sum())
        setattr(net, name, df)
    return net


def pandapower_dump_via_subprocess(text: str) -> dict[str, Any]:
    """Run the pandapower JSON net through the isolated venv and return the table dump.

    Raises:
        PandapowerSettingUp: the environment is being built (retry shortly).
        PandapowerUnavailable: the environment cannot be built or is disabled.
        ValueError: pandapower could not read the net.
    """
    py = pandapower_env.require_python()
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell, input over stdin
        [str(py), str(_DUMP_SCRIPT)], input=text, capture_output=True, text=True,
        timeout=_PANDAPOWER_TIMEOUT_S, check=False, env=environ_for_other_python(),
    )
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        raise ValueError("pandapower could not read the net: " + " | ".join(tail))
    return json.loads(proc.stdout)


def network_from_pandapower_json(
    text: str, *, extra_line_data: bool = False, use_pandapower_index: bool = False
) -> pypsa.Network:
    """pandapower net (``pandapower.to_json`` text) -> ``import_from_pandapower_net``.

    pandapower itself runs in an isolated venv (subprocess, see
    :func:`pandapower_dump_via_subprocess`); the PyPSA mapping is PyPSA's own
    ``import_from_pandapower_net`` applied to the rebuilt tables.

    Raises:
        PandapowerSettingUp: the isolated environment is being built (retry shortly).
        PandapowerUnavailable: the isolated environment is missing and cannot be built.
        ValueError: pandapower could not parse the JSON.
    """
    dump = pandapower_dump_via_subprocess(text)
    net = _net_from_dump(dump)
    n = pypsa.Network()
    n.import_from_pandapower_net(
        net, extra_line_data=extra_line_data, use_pandapower_index=use_pandapower_index
    )
    if net.renamed and not use_pandapower_index:
        n.meta = {**(n.meta or {}), "ragnarok_import_notes": [
            "PyPSA needs one name per component. Rows without a name or with a repeated one are named after their table and index (load 3): "
            + ", ".join(f"{count} in {table}" for table, count in net.renamed.items()) + "."]}
    return n


def pandapower_available() -> bool:
    """True when the isolated pandapower environment is ready to use."""
    return pandapower_python() is not None


def model_from_network(network: pypsa.Network) -> dict[str, list[dict[str, Any]]]:
    """Workbook-model JSON of an imported network (shared by all import endpoints), its ``fom_cost`` per year."""
    fixed_cost = use("retirement_app.fixed_cost")

    return fixed_cost.from_run(network_to_model(network), network)
