"""Region & Carrier Analyzer — backend (server-side) plugin.

Backend port of the former frontend plugin (v6, browser JS). The browser
version read ``result.assetDetails`` from the page — which is EMPTY when a
backend-STORED run is viewed (the light "View result" payload strips every
per-component series), so its charts and flow map came up blank. This version
runs ``analyze`` inside the Ragnarok backend and reads the run straight from
the server-side run store (``backend.app.run_store``): granular SQL reads of
just the three series it needs, no 100+ MB bundle reassembly, nothing shipped
to the browser.

Hooks (see ``backend/app/core/extensions/plugins.py`` for the contract):

* ``analyze(result, config)`` — aggregates the chosen stored run (blank =
  most recent) to regional output and returns chart specs + tables. The
  ``result`` argument from the request is ignored; the run store is the
  source of truth.
* ``options(name, config, ctx)`` — ``/runs`` lists the stored runs for the
  "Stored run" dropdown.

Output (rendered by the host's chart components, ``kind`` line/area/bar/donut/map):

1. system carrier-mix donut
2. generation-by-region stacked bar
3. per-region carrier-mix donut + hourly stacked area (region configurable)
4. inter-region net-flow bar
5. inter-region flow MAP (region nodes sized by generation, carrier-mix pies,
   net flows as weighted lines)
6. the underlying tables
"""
from __future__ import annotations

import logging
from typing import Any, Callable

import pandas as pd

logger = logging.getLogger("pypsa_gui.plugins.region_analyzer")

# ── Embedded geography for the standard KR model ──────────────────────────────
# Bus -> province (official name) so a numbered nodal bus can be mapped to a
# region. A bus whose NAME is already a province/region (a region-aggregated
# model) bypasses this and matches the mapping table directly. Buses absent
# here stay per-bus and are counted as unmapped in the Settings row.
BUS_PROVINCE: dict[str, str] = {"1": "Gangwon-do", "2": "Gyeonggi-do", "3": "Gyeonggi-do", "4": "Gyeonggi-do", "5": "Gyeonggi-do", "6": "Incheon", "7": "Gyeonggi-do", "8": "Gyeonggi-do", "9": "Seoul", "10": "Gyeonggi-do", "11": "Gyeonggi-do", "12": "Seoul", "13": "Seoul", "14": "Seoul", "15": "Gyeonggi-do", "16": "Gyeonggi-do", "17": "Seoul", "18": "Seoul", "19": "Seoul", "20": "Gyeonggi-do", "21": "Incheon", "22": "Seoul", "23": "Seoul", "24": "Seoul", "25": "Incheon", "26": "Gyeonggi-do", "27": "Incheon", "28": "Gyeonggi-do", "29": "Seoul", "30": "Seoul", "31": "Seoul", "32": "Gyeonggi-do", "33": "Seoul", "34": "Incheon", "35": "Gyeonggi-do", "36": "Gyeonggi-do", "37": "Incheon", "38": "Gyeonggi-do", "39": "Gyeonggi-do", "40": "Gyeonggi-do", "41": "Gyeonggi-do", "42": "Gyeonggi-do", "43": "Gyeonggi-do", "44": "Gyeonggi-do", "45": "Gyeonggi-do", "46": "Gyeonggi-do", "47": "Gyeonggi-do", "48": "Gyeonggi-do", "49": "Gyeonggi-do", "50": "Gyeonggi-do", "51": "Gyeonggi-do", "52": "Chungcheongbuk-do", "53": "Chungcheongnam-do", "54": "Chungcheongbuk-do", "55": "Chungcheongnam-do", "56": "Chungcheongbuk-do", "57": "Chungcheongnam-do", "58": "Chungcheongnam-do", "59": "Chungcheongnam-do", "60": "Chungcheongnam-do", "61": "Chungcheongbuk-do", "62": "Chungcheongbuk-do", "63": "Chungcheongnam-do", "64": "Sejong", "65": "Gangwon-do", "66": "Gangwon-do", "67": "Gangwon-do", "68": "Gangwon-do", "69": "Gangwon-do", "70": "Gangwon-do", "71": "Gangwon-do", "72": "Gangwon-do", "73": "Gangwon-do", "74": "Gangwon-do", "75": "Gangwon-do", "76": "Gangwon-do", "77": "Gangwon-do", "78": "Gangwon-do", "79": "Gangwon-do", "80": "Gangwon-do", "81": "Chungcheongbuk-do", "82": "Gyeongsangbuk-do", "83": "Chungcheongbuk-do", "84": "Chungcheongbuk-do", "85": "Gyeongsangbuk-do", "86": "Gyeongsangbuk-do", "87": "Gyeongsangbuk-do", "88": "Gyeongsangbuk-do", "89": "Gyeongsangbuk-do", "90": "Gyeongsangbuk-do", "91": "Chungcheongbuk-do", "92": "Chungcheongbuk-do", "93": "Gyeongsangbuk-do", "94": "Gyeongsangbuk-do", "95": "Gyeongsangbuk-do", "96": "Chungcheongnam-do", "97": "Chungcheongnam-do", "98": "Daejeon", "99": "Daejeon", "100": "Chungcheongnam-do", "101": "Daejeon", "102": "Chungcheongbuk-do", "103": "Chungcheongnam-do", "104": "Chungcheongnam-do", "105": "Chungcheongnam-do", "106": "Chungcheongnam-do", "107": "Jeonbuk-do", "108": "Jeonbuk-do", "109": "Jeonbuk-do", "110": "Jeonbuk-do", "111": "Jeonbuk-do", "112": "Jeonbuk-do", "113": "Jeonbuk-do", "114": "Jeonbuk-do", "115": "Jeonbuk-do", "116": "Jeonbuk-do", "117": "Jeonbuk-do", "118": "Jeonbuk-do", "119": "Jeonbuk-do", "120": "Jeonbuk-do", "121": "Jeollanam-do", "122": "Jeollanam-do", "123": "Jeollanam-do", "124": "Jeollanam-do", "125": "Jeollanam-do", "126": "Gwangju", "127": "Gwangju", "128": "Gwangju", "129": "Jeollanam-do", "130": "Jeollanam-do", "131": "Jeollanam-do", "132": "Jeollanam-do", "133": "Jeollanam-do", "134": "Jeollanam-do", "135": "Jeollanam-do", "136": "Jeollanam-do", "137": "Jeollanam-do", "138": "Jeollanam-do", "139": "Jeollanam-do", "140": "Jeollanam-do", "141": "Jeollanam-do", "142": "Jeollanam-do", "143": "Jeollanam-do", "144": "Jeollanam-do", "145": "Jeollanam-do", "146": "Daegu", "147": "Chungcheongbuk-do", "148": "Gyeongsangbuk-do", "149": "Gyeongsangbuk-do", "150": "Gyeongsangbuk-do", "151": "Gyeongsangbuk-do", "152": "Gyeongsangbuk-do", "153": "Gyeongsangbuk-do", "154": "Gyeongsangbuk-do", "155": "Daegu", "156": "Daegu", "157": "Daegu", "158": "Gyeongsangbuk-do", "159": "Gyeongsangbuk-do", "160": "Daegu", "161": "Gyeongsangbuk-do", "162": "Gyeongsangnam-do", "163": "Gyeongsangbuk-do", "164": "Gyeongsangnam-do", "165": "Ulsan", "166": "Ulsan", "167": "Ulsan", "168": "Gyeongsangnam-do", "169": "Gyeongsangnam-do", "170": "Gyeongsangnam-do", "171": "Gyeongsangnam-do", "172": "Gyeongsangnam-do", "173": "Gyeongsangnam-do", "174": "Gyeongsangnam-do", "175": "Busan", "176": "Gyeongsangnam-do", "177": "Gyeongsangnam-do", "178": "Gyeongsangnam-do", "179": "Busan", "180": "Gyeongsangnam-do", "181": "Busan", "182": "Busan", "183": "Gyeongsangnam-do", "184": "Busan", "185": "Busan", "186": "Busan", "187": "Busan", "188": "Gyeongsangnam-do", "189": "Gyeongsangnam-do", "190": "Gyeongsangnam-do", "191": "Gyeongsangnam-do", "192": "Gyeongsangnam-do", "193": "Gyeongsangnam-do", "194": "Jeju-do", "195": "Gyeongsangbuk-do", "196": "Gyeongsangbuk-do", "197": "Jeollanam-do", "198": "Jeonbuk-do", "199": "Gyeonggi-do", "200": "Gyeonggi-do", "201": "Gyeonggi-do", "202": "Chungcheongnam-do", "203": "Incheon", "204": "Incheon"}

# Approximate centroid (lat, lon) per province official name. A region
# (province group) centroid is the mean of its member provinces' centroids.
PROVINCE_CENTROID: dict[str, tuple[float, float]] = {
    "Gangwon-do": (37.8, 128.2), "Gyeonggi-do": (37.4, 127.2), "Gyeongsangnam-do": (35.4, 128.2),
    "Gyeongsangbuk-do": (36.4, 128.9), "Gwangju": (35.16, 126.85), "Daegu": (35.87, 128.60),
    "Daejeon": (36.35, 127.38), "Busan": (35.18, 129.07), "Seoul": (37.57, 126.98),
    "Sejong": (36.48, 127.29), "Ulsan": (35.54, 129.31), "Incheon": (37.46, 126.71),
    "Jeollanam-do": (34.9, 126.9), "Jeonbuk-do": (35.7, 127.1), "Jeju-do": (33.38, 126.55),
    "Chungcheongnam-do": (36.5, 126.8), "Chungcheongbuk-do": (36.8, 127.7),
}

# Region names in Korean script, as a model may hold them -> the names used here.
NATIVE_NAMES: dict[str, str] = {
    "\uac15\uc6d0": "Gangwon", "\uacbd\uae30": "Gyeonggi", "\uacbd\ub0a8": "Gyeongnam", "\uacbd\ubd81": "Gyeongbuk",
    "\uad11\uc8fc": "Gwangju", "\ub300\uad6c": "Daegu", "\ub300\uc804": "Daejeon", "\ubd80\uc0b0": "Busan",
    "\uc11c\uc6b8": "Seoul", "\uc138\uc885": "Sejong", "\uc6b8\uc0b0": "Ulsan", "\uc778\ucc9c": "Incheon",
    "\uc804\ub0a8": "Jeonnam", "\uc804\ubd81": "Jeonbuk", "\uc81c\uc8fc": "Jeju", "\ucda9\ub0a8": "Chungnam",
    "\ucda9\ubd81": "Chungbuk", "\uac15\uc6d0\ud2b9\ubcc4\uc790\uce58\ub3c4": "Gangwon-do",
    "\uacbd\uae30\ub3c4": "Gyeonggi-do", "\uacbd\uc0c1\ub0a8\ub3c4": "Gyeongsangnam-do",
    "\uacbd\uc0c1\ubd81\ub3c4": "Gyeongsangbuk-do", "\uad11\uc8fc\uad11\uc5ed\uc2dc": "Gwangju",
    "\ub300\uad6c\uad11\uc5ed\uc2dc": "Daegu", "\ub300\uc804\uad11\uc5ed\uc2dc": "Daejeon",
    "\ubd80\uc0b0\uad11\uc5ed\uc2dc": "Busan", "\uc11c\uc6b8\ud2b9\ubcc4\uc2dc": "Seoul",
    "\uc138\uc885\ud2b9\ubcc4\uc790\uce58\uc2dc": "Sejong", "\uc6b8\uc0b0\uad11\uc5ed\uc2dc": "Ulsan",
    "\uc778\ucc9c\uad11\uc5ed\uc2dc": "Incheon", "\uc804\ub77c\ub0a8\ub3c4": "Jeollanam-do",
    "\uc804\ubd81\ud2b9\ubcc4\uc790\uce58\ub3c4": "Jeonbuk-do",
    "\uc81c\uc8fc\ud2b9\ubcc4\uc790\uce58\ub3c4": "Jeju-do", "\ucda9\uccad\ub0a8\ub3c4": "Chungcheongnam-do",
    "\ucda9\uccad\ubd81\ub3c4": "Chungcheongbuk-do", "\uc721\uc9c0": "Mainland", "\uc218\ub3c4\uad8c": "Capital area",
    "\uacbd\uc0c1": "Gyeongsang", "\uc804\ub77c": "Jeolla", "\ucda9\uccad": "Chungcheong",
}

# Output series read from the run store: (series sheet, model sheet) per
# branch component. p0 = MW into the branch at bus0 (PyPSA sign convention).
_BRANCH_SHEETS = (
    ("lines-p0", "lines"),
    ("links-p0", "links"),
    ("transformers-p0", "transformers"),
)

# Unbounded page/window sizes for the granular run-store readers — the reads
# below must return WHOLE sheets/series, not a downsampled preview.
_ALL_ROWS = 10**9


def _key(value: Any) -> str:
    """Normalise a bus/name cell to a string key ("9", not "9.0")."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value if value is not None else "").strip()


def _num(value: Any) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0.0
    return n if n == n else 0.0  # NaN -> 0


def _iso_label(iso: str) -> str:
    """Snapshot label "HH:MM" from an ISO timestamp (no TZ shifts)."""
    t = iso.find("T")
    return iso[t + 1 : t + 6] if 0 <= t and len(iso) >= t + 6 else iso


def _run_store() -> Any:
    from backend.app import run_store

    return run_store


def _series_frame(rs: Any, run_name: str, sheet: str) -> pd.DataFrame | None:
    """One FULL output series as a numeric frame indexed by snapshot string."""
    win = rs.run_series_window(run_name, sheet, max_points=_ALL_ROWS)
    if not win or not win.get("rows"):
        return None
    df = pd.DataFrame(win["rows"])
    idx = win.get("indexCol") or "snapshot"
    if idx in df.columns:
        df = df.set_index(df[idx].astype(str)).drop(columns=[idx])
    return df.apply(pd.to_numeric, errors="coerce").fillna(0.0)


def _model_rows(rs: Any, run_name: str, sheet: str) -> list[dict[str, Any]]:
    page = rs.run_model_sheet_page(run_name, sheet, offset=0, limit=_ALL_ROWS)
    return list(page["rows"]) if page and page.get("rows") else []


def _make_region_resolver(
    cfg: dict[str, Any],
    unmapped: set[str],
    bus_province: dict[str, str] | None = None,
) -> tuple[Callable[[Any], str], str]:
    """(bus -> region) resolver + the mapping-table column in effect.

    Resolution order:
    1. per-bus mode: the bus IS the region;
    2. bus name found in the mapping table (short/official) -> mapped region;
    3. bus name IS already a region value (an aggregated model whose buses are
       regions) -> itself;
    4. the bus's OWN ``province`` column from the run's buses sheet
       (``bus_province``) -> mapped region. This is what includes NEW buses
       (added beyond the reference grid, or with non-numeric names): as long as
       the bus carries a province it is grouped, never left per-bus;
    5. legacy fallback — numbered reference bus -> embedded ``BUS_PROVINCE``
       (the hardcoded 1..204 KR grid) for runs whose buses sheet has no province;
    6. otherwise unmapped: stays per-bus and is counted.
    """
    bus_province = bus_province or {}
    by_region = cfg.get("aggregate_by_region") is not False  # default on
    rc = str(cfg.get("region_column") or "").strip()
    col = "short" if rc == "province" else rc
    lookup: dict[str, str] = {}
    if by_region and col:
        for row in cfg.get("province_mapping") or []:
            if not isinstance(row, dict):
                continue
            value = str(row.get(col) or "").strip()
            if not value:
                continue
            for k in ("short", "official"):
                name = str(row.get(k) or "").strip()
                if name:
                    lookup[name] = value
        # The model or the table may hold a name in Korean script: either spelling finds the row.
        for native, name in NATIVE_NAMES.items():
            if name in lookup:
                lookup.setdefault(native, lookup[name])
            elif native in lookup:
                lookup[name] = lookup[native]
    # Region values that an already-aggregated bus may be named after (so a
    # bus literally called "Gangwon" / a group value resolves to itself, not unmapped).
    region_values = set(lookup.values())

    def _from_province(province: str) -> str:
        province = province.strip()
        if col and province in lookup:
            return lookup[province]
        return NATIVE_NAMES.get(province, province)

    def resolve(bus: Any) -> str:
        b = _key(bus)
        if not by_region:
            return b
        if col and b in lookup:
            return lookup[b]
        if b in region_values:
            return b
        if NATIVE_NAMES.get(b) in region_values:
            return NATIVE_NAMES[b]
        # The bus's own province from the model wins over the hardcoded grid,
        # so new buses with a province are always grouped.
        province = bus_province.get(b) or BUS_PROVINCE.get(b)
        if province:
            return _from_province(province)
        unmapped.add(b)
        return b

    return resolve, col


def _region_centroid_fn(
    cfg: dict[str, Any], col: str
) -> Callable[[str], tuple[float, float] | None]:
    """Region -> (lat, lon): a province directly, else the mean of the mapping
    table's member provinces for that region value."""
    officials: dict[str, list[str]] = {}
    for row in cfg.get("province_mapping") or []:
        if not isinstance(row, dict):
            continue
        official = str(row.get("official") or "").strip()
        if not official:
            continue
        region = str(row.get(col) or "").strip() if col else ""
        region = region or str(row.get("short") or "").strip()
        if region:
            officials.setdefault(region, []).append(official)

    def centroid(region: str) -> tuple[float, float] | None:
        name = NATIVE_NAMES.get(region, region)
        if name in PROVINCE_CENTROID:
            return PROVINCE_CENTROID[name]
        members = [NATIVE_NAMES.get(o, o) for o in officials.get(region, [])]
        points = [PROVINCE_CENTROID[o] for o in members if o in PROVINCE_CENTROID]
        if not points:
            return None
        return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))

    return centroid


def analyze(result: dict[str, Any] | None, config: dict[str, Any]) -> dict[str, Any]:
    """Output-tab analytics: regional generation/flow charts + tables + flow map.

    ``result`` (the request body's result) is ignored — the run store is the
    source of truth, so this works on any stored run regardless of what the
    browser is currently viewing. Never raises: every failure degrades to an
    actionable ``{"note": …}``.
    """
    del result
    cfg = {k: v for k, v in (config or {}).items() if k != "__plugin_data_dir__"}
    try:
        rs = _run_store()
    except Exception as exc:  # noqa: BLE001 — degrade, never break the Output tab
        return {"note": f"Run store unavailable: {exc}"}

    run_name = str(cfg.get("run_name") or "").strip()
    if not run_name:
        runs = rs.list_runs()
        if not runs:
            return {"note": "No stored runs yet — run the model with 'Store run in backend' enabled, then come back."}
        run_name = str(runs[0].get("name") or "")
    try:
        return _analyze_run(rs, run_name, cfg)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Region analysis failed for run %s", run_name)
        return {"note": f"Analysis of {run_name!r} failed: {exc}"}


def _analyze_run(rs: Any, run_name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    gen_p = _series_frame(rs, run_name, "generators-p")
    if gen_p is None:
        return {"note": f"Run {run_name!r} has no generator dispatch series."}

    light = rs.get_run_analytics(run_name) or {}
    weight = _num(cfg.get("snapshot_weight")) or _num(light.get("snapshotWeight")) or 1.0

    unit = str(cfg.get("energy_unit") or "GWh").upper()
    scale = 1.0 if unit == "MWH" else 1e-6 if unit == "TWH" else 1e-3
    unit_label = "MWh" if unit == "MWH" else "TWh" if unit == "TWH" else "GWh"
    energy = lambda mwh: round(mwh * scale, 4)  # noqa: E731 — mirrors the JS helper

    by_carrier = cfg.get("aggregate_by_carrier") is not False  # default on
    unmapped: set[str] = set()
    # Read each bus's own province from the run's buses sheet (case-insensitive
    # "Province"/"province"), so any bus carrying a province — including NEW
    # buses beyond the hardcoded reference grid — is grouped correctly.
    bus_province: dict[str, str] = {}
    for row in _model_rows(rs, run_name, "buses"):
        name = _key(row.get("name"))
        if not name:
            continue
        prov = row.get("province")
        if prov in (None, ""):
            prov = row.get("Province")
        prov_str = str(prov).strip() if prov is not None else ""
        if prov_str and prov_str.lower() != "nan":
            bus_province[name] = prov_str
    region_of, mapping_col = _make_region_resolver(cfg, unmapped, bus_province)

    # Generator name -> (region, carrier, capacity MW). p_nom_opt (solved)
    # wins over the input p_nom when the run optimised capacity.
    p_nom_opt = ((light.get("result") or {}).get("outputs") or {}).get("static") or {}
    p_nom_opt = p_nom_opt.get("generators") or {}
    gen_region: dict[str, str] = {}
    gen_carrier: dict[str, str] = {}
    gen_capacity: dict[str, float] = {}
    for row in _model_rows(rs, run_name, "generators"):
        name = _key(row.get("name"))
        if not name:
            continue
        gen_region[name] = region_of(row.get("bus"))
        carrier = str(row.get("carrier") or "").strip() or "(none)"
        gen_carrier[name] = carrier if by_carrier else "all"
        opt = (p_nom_opt.get(name) or {}).get("p_nom_opt") if isinstance(p_nom_opt.get(name), dict) else None
        gen_capacity[name] = _num(opt) or _num(row.get("p_nom"))

    gen_cols = [c for c in gen_p.columns if c in gen_region]
    if not gen_cols:
        return {"note": f"Run {run_name!r}: no dispatch column matches a generators-sheet name."}
    pos = gen_p[gen_cols].clip(lower=0.0)
    snapshots = [str(s) for s in gen_p.index]
    n_snap = len(snapshots)
    max_hours = int(_num(cfg.get("max_hours")) or 168)
    hours_shown = min(n_snap, max_hours) if max_hours > 0 else n_snap
    labels = [_iso_label(s) for s in snapshots]

    # ── Generation totals: region × carrier (MWh) + capacity (MW) ─────────────
    energy_per_gen = pos.sum(axis=0) * weight  # MWh per generator
    gen_total: dict[str, dict[str, float]] = {}
    cap_total: dict[str, dict[str, float]] = {}
    for name in gen_cols:
        r, c = gen_region[name], gen_carrier[name]
        gen_total.setdefault(r, {})[c] = gen_total.get(r, {}).get(c, 0.0) + float(energy_per_gen[name])
        cap_total.setdefault(r, {})[c] = cap_total.get(r, {}).get(c, 0.0) + gen_capacity[name]
    regions = sorted(gen_total)
    carriers = sorted({c for per in gen_total.values() for c in per})
    region_total = {r: sum(gen_total[r].values()) for r in regions}
    carrier_total: dict[str, float] = {}
    for per in gen_total.values():
        for c, mwh in per.items():
            carrier_total[c] = carrier_total.get(c, 0.0) + mwh
    total_generation = sum(carrier_total.values())

    # ── Curtailment by region (MWh) ───────────────────────────────────────────
    # Reuse the per-generator curtailmentMwh the run store already computed
    # (renewable available-minus-dispatched, snapshot-weighted) and fold it onto
    # each generator's region — so the total never recomputes the physics here.
    gen_energy_rows = (light.get("result") or {}).get("generatorEnergy") or []
    curtail_total: dict[str, float] = {}
    for row in gen_energy_rows:
        mwh = _num(row.get("curtailmentMwh"))
        if mwh <= 0.0:
            continue
        region = gen_region.get(_key(row.get("name")))
        if region is None:
            continue
        curtail_total[region] = curtail_total.get(region, 0.0) + mwh
    total_curtailment = sum(curtail_total.values())

    # ── Inter-region flows (lines + links + transformers) ─────────────────────
    pair_net: dict[tuple[str, str], float] = {}
    pair_gross: dict[tuple[str, str], float] = {}
    for series_sheet, model_sheet in _BRANCH_SHEETS:
        flows = _series_frame(rs, run_name, series_sheet)
        if flows is None:
            continue
        endpoints = {
            _key(row.get("name")): (region_of(row.get("bus0")), region_of(row.get("bus1")))
            for row in _model_rows(rs, run_name, model_sheet)
        }
        for branch in flows.columns:
            ends = endpoints.get(_key(branch))
            if ends is None or ends[0] == ends[1]:
                continue
            a, b = ends
            sign = 1.0
            if a > b:
                a, b, sign = b, a, -1.0
            p0 = flows[branch]
            pair_net[(a, b)] = pair_net.get((a, b), 0.0) + float(p0.sum()) * sign * weight
            pair_gross[(a, b)] = pair_gross.get((a, b), 0.0) + float(p0.abs().sum()) * weight

    flow_rows = sorted(
        (
            {
                "from": a if net >= 0 else b,
                "to": b if net >= 0 else a,
                f"net_{unit_label}": energy(abs(net)),
                f"gross_{unit_label}": energy(pair_gross[(a, b)]),
            }
            for (a, b), net in pair_net.items()
        ),
        key=lambda r: -r[f"net_{unit_label}"],
    )

    # ── Selected region for the per-region deep-dive charts ───────────────────
    rc = str(cfg.get("region_column") or "province").strip()
    sel_field = {
        "province": "chart_region_province", "group1": "chart_region_group1",
        "group2": "chart_region_group2", "group3": "chart_region_group3",
        "singlenode": "chart_region_singlenode",
    }.get(rc, "chart_region_province")
    wanted = str(cfg.get(sel_field) or cfg.get("chart_region") or "").strip()
    selected = wanted if wanted in gen_total else max(regions, key=lambda r: region_total[r], default="")

    sel_hourly: dict[str, pd.Series] = {}
    if selected:
        sel_cols = [g for g in gen_cols if gen_region[g] == selected]
        for c in sorted({gen_carrier[g] for g in sel_cols}):
            cols = [g for g in sel_cols if gen_carrier[g] == c]
            sel_hourly[c] = pos[cols].sum(axis=1)

    # ── Chart specs (host renders: kind donut/bar/area/map) ───────────────────
    donut_system = {
        "kind": "donut",
        "description": f"System generation by carrier ({unit_label})",
        "slices": [
            {"label": c, "value": energy(carrier_total[c])}
            for c in carriers
            if carrier_total.get(c, 0.0) > 0
        ],
    }
    bar_by_region = {
        "kind": "bar", "stacked": True,
        "description": f"Generation by region ({unit_label})",
        "xAxisTitle": "region", "yAxisTitle": unit_label,
        "series": [{"key": c} for c in carriers],
        "rows": [
            {"label": r, **{c: energy(gen_total[r].get(c, 0.0)) for c in carriers}}
            for r in regions
        ],
    }
    donut_region = {
        "kind": "donut",
        "description": f"Carrier mix — {selected} ({unit_label})",
        "slices": [
            {"label": c, "value": energy(gen_total.get(selected, {}).get(c, 0.0))}
            for c in carriers
            if gen_total.get(selected, {}).get(c, 0.0) > 0
        ],
    }
    sel_carriers = sorted(sel_hourly)
    area_region = {
        "kind": "area", "stacked": True,
        "description": f"Hourly generation — {selected} (MW, first {hours_shown} of {n_snap} snapshots)",
        "xAxisTitle": "snapshot", "yAxisTitle": "MW",
        "series": [{"key": c} for c in sel_carriers],
        "rows": [
            {"label": labels[i], **{c: round(float(sel_hourly[c].iloc[i]), 3) for c in sel_carriers}}
            for i in range(hours_shown)
        ],
    }
    flow_bar = {
        "kind": "bar",
        "description": f"Inter-region net flow ({unit_label})",
        "yAxisTitle": unit_label,
        "series": [{"key": "net", "label": f"net {unit_label}"}],
        "rows": [{"label": f"{f['from']}→{f['to']}", "net": f[f"net_{unit_label}"]} for f in flow_rows],
    }
    curtail_regions = sorted(curtail_total, key=lambda r: -curtail_total[r])
    curtail_bar = {
        "kind": "bar",
        "description": f"Curtailment by region ({unit_label})",
        "yAxisTitle": unit_label,
        "series": [{"key": "curtailment", "label": f"curtailment {unit_label}"}],
        "rows": [{"label": r, "curtailment": energy(curtail_total[r])} for r in curtail_regions],
    }

    centroid_of = _region_centroid_fn(cfg, mapping_col)
    map_nodes = []
    located: set[str] = set()
    for r in regions:
        point = centroid_of(r)
        if point is None:
            continue
        located.add(r)
        mix = [
            {"label": c, "value": energy(gen_total[r].get(c, 0.0))}
            for c in carriers
            if gen_total[r].get(c, 0.0) > 0
        ]
        map_nodes.append({
            "id": r, "label": r, "lat": point[0], "lon": point[1],
            "value": energy(region_total[r]), "mix": mix,
        })
    map_edges = [
        {
            "from": f["from"], "to": f["to"], "value": f[f"net_{unit_label}"],
            "label": f"{f['from']} → {f['to']}: {f[f'net_{unit_label}']} {unit_label}",
        }
        for f in flow_rows
        if f["from"] in located and f["to"] in located
    ]
    flow_map = {
        "kind": "map",
        "description": (
            f"Generation mix by node ({unit_label}) — pie = carrier mix, "
            "size = total generation, line width = net inter-region flow"
        ),
        "nodes": map_nodes, "edges": map_edges,
    }

    # ── Tables ─────────────────────────────────────────────────────────────────
    generation_table = [
        {
            "region": r,
            **{c: energy(gen_total[r].get(c, 0.0)) for c in carriers},
            f"Total_{unit_label}": energy(region_total[r]),
        }
        for r in regions
    ]
    capacity_table = (
        [
            {
                "region": r,
                **{c: round(cap_total.get(r, {}).get(c, 0.0), 2) for c in carriers},
                "Total_MW": round(sum(cap_total.get(r, {}).values()), 2),
            }
            for r in regions
        ]
        if by_carrier
        else None
    )
    carrier_table = sorted(
        (
            {
                "carrier": c,
                f"energy_{unit_label}": energy(carrier_total[c]),
                "share_pct": round(carrier_total[c] / total_generation * 100, 2) if total_generation > 0 else 0,
            }
            for c in carriers
        ),
        key=lambda r: -r[f"energy_{unit_label}"],
    )
    # Curtailment by region — total + its share of that region's generation.
    curtailment_table = [
        {
            "region": r,
            f"curtailment_{unit_label}": energy(curtail_total[r]),
            "share_of_gen_pct": (
                round(curtail_total[r] / region_total[r] * 100, 2)
                if region_total.get(r, 0.0) > 0 else 0
            ),
        }
        for r in curtail_regions
    ]

    grouping = (
        "per-bus"
        if cfg.get("aggregate_by_region") is False
        else (str(cfg.get("region_column") or "") or "identity (bus = region)")
    )
    out: dict[str, Any] = {}
    out["Settings"] = (
        f"run={run_name}, group by={grouping}, regions={len(regions)}, "
        f"unit={unit_label}, weight={round(weight, 4)}h"
        + (f", UNMAPPED buses={len(unmapped)} (kept per-bus — check model/bus numbering)" if unmapped else "")
    )
    out[f"Total generation ({unit_label})"] = energy(total_generation)
    out[f"Total curtailment ({unit_label})"] = energy(total_curtailment)
    out["Carrier mix (system)"] = donut_system
    out["Generation by region"] = bar_by_region
    out["Curtailment by region"] = curtail_bar
    out[f"Carrier mix — {selected}"] = donut_region
    out[f"Hourly generation — {selected}"] = area_region
    out["Inter-region net flow"] = flow_bar
    out["Inter-region flow map"] = flow_map
    out[f"Generation by region — table ({unit_label})"] = generation_table
    if capacity_table is not None:
        out["Capacity by region — table (MW)"] = capacity_table
    out[f"Curtailment by region — table ({unit_label})"] = curtailment_table
    out[f"Carrier totals — table ({unit_label})"] = carrier_table
    out[f"Regional flow — table ({unit_label})"] = flow_rows
    return out


def options(name: str, config: dict[str, Any], ctx: Any) -> list[dict[str, Any]]:
    """On-demand dropdown rows. ``/runs`` lists the stored runs, newest first."""
    del config, ctx
    if name != "/runs":
        return []
    try:
        rs = _run_store()
        rows = []
        for meta in rs.list_runs():
            run = str(meta.get("name") or "")
            if not run:
                continue
            label = str(meta.get("label") or run)
            saved = str(meta.get("savedAt") or "")[:10]
            rows.append({"name": run, "display": f"{label} ({saved})" if saved else label})
        return rows
    except Exception:  # noqa: BLE001 — an empty dropdown beats a broken form
        logger.exception("Failed to list stored runs")
        return []
