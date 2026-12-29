"""The KPG193 family: where each edition is, and one parser for all of them.

Three editions of the same 193-bus grid, each read at a PINNED commit, so a file that the
source renames or removes later cannot break an import:

  * KPG193 v1.5: one static network with 365 daily scenarios (``agm-center/kpg-193``, last commit with v1.5).
  * KPG193 v2.0.0: one dataset per year, 2022-2025 (``agm-center/kpg-193``).
  * KPG193 BPESD11: one planned network per year, 2024-2038 (``agm-center/kpg-193-bpesd11``).

An :class:`Edition` says where the files of one dataset are and what they mean; a :class:`Source` is a
set of editions that the user chooses from. The files are known from the edition, so nothing is listed at run time.
Files are at ``https://raw.githubusercontent.com/<repo>/<commit>/<folder>/<path>``.

Differences in meaning between v1.5 and the later editions:

  * The later cases state NET loads at 1 January hour 1, after renewables, hydro and pumped storage. The static
    load is taken from the demand profile of that hour.
  * Generator ``status`` is the commitment at that hour, not availability: a unit with capacity is in service.
  * Pumped storage is described by unit and group tables and becomes ``storage_units``.
  * The hours carry the calendar year of the dataset; v1.5 days are labelled as days of 2024.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from backend.app.hook_registry.table import use
from backend.tools.data.context import ImportContext
from backend.tools.data.entries import number
from backend.tools.data.protocol import DatabaseMeta, FetchResult, Filter, Provenance

UpstreamNotFound = use("upstream.UpstreamNotFound")

PROFILE_FETCH_CONCURRENCY = 6  # polite parallelism against raw.githubusercontent
PROFILE_DAYS_DEFAULT = 7

# ── Editions ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Edition:
    """One dataset of the family: its files at a fixed commit and what they mean."""

    source: str  # "KPG193" | "KPG193 BPESD11": in messages and the ``source`` column
    choice: str  # value of the source's edition filter
    label: str
    repo: str
    commit: str
    folder: str
    calendar_year: int  # year of the hourly labels
    days: int  # daily profile files
    #: file kind -> path in the folder; ``{day}`` is the day of the year
    paths: dict[str, str]
    #: the case states net loads at one operating point (v2 and later)
    operating_point_case: bool = True
    #: hydro generators from the unit table, because the bus file mixes in pumped storage
    hydro_from_units: bool = False
    capacity_year: int = 0
    left_out: str = ""

    def path(self, kind: str, day: int | None = None) -> str:
        return f"{self.folder}/{self.paths[kind].format(day=day)}"

    def url(self, path: str) -> str:
        return f"https://raw.githubusercontent.com/{self.repo}/{self.commit}/{path}"

    def file_urls(self) -> list[str]:
        """One file of each kind that the four datasets read; of the daily ones, day 1."""
        return [self.url(self.path(kind, 1)) for kind in self.paths]


@dataclass(frozen=True)
class Source:
    """A set of editions that is one entry in the list of databases."""

    source_id: str
    source_label: str
    name: str
    id_prefix: str
    homepage: str
    version_hint: str
    editions: tuple[Edition, ...]
    edition_filter: Filter
    default: Edition
    checked: tuple[Edition, ...]  # editions the source-health check asks for

    def resolve(self, filters: dict[str, Any]) -> Edition:
        """The edition that the filters name; without a choice, the default one."""
        key = self.edition_filter.id
        wanted = str(filters.get(key) or "latest").strip().lower()
        if wanted == "latest":
            found = self.default
        else:
            tag = wanted.removeprefix("kpg193_").replace(".", "_")
            match = next((e for e in self.editions if e.choice.lower() == tag), None)
            if match is None:
                known = ", ".join(e.choice for e in self.editions)
                raise RuntimeError(f'{self.name}: {key} "{filters.get(key)}" not found. Available: {known}')
            found = match
        # Before v2 the capacity year was a choice of its own. Each edition has one.
        year = str(filters.get("renewable_year") or "latest").strip()
        if year not in ("latest", str(found.capacity_year)):
            raise RuntimeError(
                f'{self.name}: renewable year "{year}" not found in {found.label}. Available: {found.capacity_year}'
            )
        return found

    def required_file_urls(self) -> list[str]:
        """One file of each kind that the four datasets read, for the editions of ``checked``."""
        return [url for edition in self.checked for url in edition.file_urls()]

    def filters_for_profiles(self) -> list[Filter]:
        days = max(e.days for e in self.editions)
        return [
            Filter(
                id="profile_start",
                label="Profile start (month and day)",
                kind="date",
                default=f"{self.default.calendar_year}-01-01",
                description=(
                    "First day of the hourly window. Only the month and the day count: the hours carry the calendar "
                    "year of the chosen dataset (v1.5 days are labelled 2024). 29 February is there in leap years."
                ),
            ),
            Filter(
                id="profile_days",
                label="Profile length",
                kind="number",
                default=PROFILE_DAYS_DEFAULT,
                min=1,
                max=days,
                step=1,
                unit="days",
                description=(
                    "How many days to fetch from the start (24 hourly snapshots each, one CSV per day and profile). "
                    f"The window ends with the dataset: 365 days, {days} in a leap year."
                ),
            ),
        ]


def _days_in(year: int) -> int:
    return (date(year + 1, 1, 1) - date(year, 1, 1)).days


_KPG193_REPO = "agm-center/kpg-193"  # called "kpg-testgrid" before v2.0
_KPG193_COMMIT = "8e57641980b26b1a3f723b1538e34eef00e9e4cc"  # v2.0.0
_BPESD11_REPO = "agm-center/kpg-193-bpesd11"
_BPESD11_COMMIT = "dc81050e5dcb7b613fcfdeb5a2e873b716f7ff22"  # v2.0.1

_LEFT_OUT = (
    "daily generation limits of hydro and pumped-storage groups, unit commitment, quadratic and no-load cost, "
    "ramp limits, minimum up and down times, minimum output of pumped-storage units"
)

V1_5 = Edition(
    source="KPG193",
    choice="v1_5",
    label="v1_5",
    repo=_KPG193_REPO,
    commit="7d0bc9f5ba588aea2bf0e0fefb1eff134a3d4544",  # 2026-04-03, the last commit with v1.5
    folder="kpg193_v1_5",
    # 365 representative days; the reference build labels them as the days from 1 January 2024.
    calendar_year=2024,
    days=365,
    paths={
        "case": "network/m/KPG193_ver1_5.m",
        "buses": "network/location/bus_location.csv",
        "solar": "renewables_capacity/solar_generators_2022.csv",
        "wind": "renewables_capacity/wind_generators_2022.csv",
        "hydro": "renewables_capacity/hydro_generators_2022.csv",
        "demand": "profile/demand/daily_demand_{day}.csv",
        "renewables": "profile/renewables/renewables_{day}.csv",
    },
    operating_point_case=False,
    capacity_year=2022,
)


def _v2(year: int) -> Edition:
    folder = f"kpg193_v2_0_0_{year}"
    metadata = "network/metadata"
    return Edition(
        source="KPG193",
        choice=f"v2_0_0_{year}",
        label=f"v2.0.0 {year}",
        repo=_KPG193_REPO,
        commit=_KPG193_COMMIT,
        folder=folder,
        calendar_year=year,
        days=_days_in(year),
        paths={
            "case": f"network/m/{folder}.m",
            "buses": f"{metadata}/bus_metadata/bus_metadata_{year}.csv",
            "lines": f"{metadata}/line_metadata/line_metadata_{year}.csv",
            "units": f"{metadata}/hydropower_metadata/hydropower_unit_metadata_{year}.csv",
            "groups": f"{metadata}/hydropower_metadata/hydropower_group_metadata_{year}.csv",
            "solar": f"renewables_capacity/solar_generators_{year}.csv",
            "wind": f"renewables_capacity/wind_generators_{year}.csv",
            "hydro": f"renewables_capacity/hydropower_generators_{year}.csv",
            "demand": "profile/demand/demand_{day}.csv",
            "renewables": "profile/renewables/renewables_{day}.csv",
        },
        capacity_year=year,
        left_out=(
            f"{_LEFT_OUT}, outage schedule, weather, shunts (in the bus metadata only; the case has none), "
            "hourly pumped-storage ratios"
        ),
    )


def _bpesd11(year: int) -> Edition:
    metadata = "network/metadata"
    return Edition(
        source="KPG193 BPESD11",
        choice=str(year),
        label=str(year),
        repo=_BPESD11_REPO,
        commit=_BPESD11_COMMIT,
        folder=f"kpg193_v2_0_{year}",
        calendar_year=year,
        days=_days_in(year),
        paths={
            "case": f"network/m/KPG193_ver2_0_{year}.m",
            "buses": f"{metadata}/bus_metadata/bus_metadata_{year}.csv",
            "generators": f"{metadata}/generator_metadata/generator_metadata_{year}.csv",
            "units": f"{metadata}/hydropower_metadata/hydropower_unit_metadata_{year}.csv",
            "groups": f"{metadata}/hydropower_metadata/hydropower_group_metadata_{year}.csv",
            "solar": "renewables_capacity/solar_generators.csv",
            "wind": "renewables_capacity/wind_generators.csv",
            "hydro": "renewables_capacity/hydro_generators.csv",
            "demand": "profile/demand/demand_{day}.csv",
            "renewables": "profile/renewables/renewables_{day}.csv",
        },
        hydro_from_units=True,
        capacity_year=year,
        left_out=(
            f"{_LEFT_OUT}, line lengths (not in the source), records of additions and retirements (the yearly case "
            "has their effect), candidates of the alternative pathway"
        ),
    )


V2_YEARS = tuple(_v2(y) for y in range(2022, 2026))
BPESD11_YEARS = tuple(_bpesd11(y) for y in range(2024, 2039))

KPG193 = Source(
    source_id="kpg193",
    source_label="KPG193 — Korean reference grid",
    name="KPG193",
    id_prefix="kpg193",
    homepage="https://github.com/agm-center/kpg-193",
    version_hint="v2.0.0 (2022-2025) and v1.5, at fixed commits",
    editions=(*reversed(V2_YEARS), V1_5),
    default=V2_YEARS[-1],
    checked=(V2_YEARS[-1], V1_5),
    edition_filter=Filter(
        id="version",
        label="Dataset version and year",
        kind="select",
        default="latest",
        options=[
            {"value": "latest", "label": f"newest ({V2_YEARS[-1].label})"},
            *({"value": e.choice, "label": e.label} for e in reversed(V2_YEARS)),
            {"value": V1_5.choice, "label": "v1.5 (one network, 2022 capacities)"},
        ],
        description=(
            "v2.0.0 has one dataset per year, with its own network, capacities, pumped storage and hourly profiles. "
            "v1.5 is the older single network with 365 representative days. The preview note shows which one was used."
        ),
    ),
)

BPESD11 = Source(
    source_id="kpg193_bpesd11",
    source_label="KPG193 BPESD11",
    name="KPG193 BPESD11",
    id_prefix="kpg193_bpesd11",
    homepage="https://github.com/agm-center/kpg-193-bpesd11",
    version_hint="v2.0.1, 2024-2038, at a fixed commit",
    editions=BPESD11_YEARS,
    default=BPESD11_YEARS[0],
    checked=(BPESD11_YEARS[0],),
    edition_filter=Filter(
        id="year",
        label="Network year",
        kind="select",
        default=BPESD11_YEARS[0].choice,
        options=[
            {"value": e.choice, "label": e.label + (" (base year)" if e is BPESD11_YEARS[0] else "")}
            for e in BPESD11_YEARS
        ],
        description=(
            "Year of the reference expansion pathway: the network, plants, capacities and hourly profiles of that year."
        ),
    ),
)


# ── Files ────────────────────────────────────────────────────────────────────


async def fetch_text(ctx: ImportContext, edition: Edition, kind: str, day: int | None = None) -> str:
    """One file of an edition. A file that is not there raises with its name."""
    path = edition.path(kind, day)
    try:
        return await ctx.http.get_text(edition.url(path))
    except UpstreamNotFound:
        raise UpstreamNotFound(
            f"{edition.source}: {path} was not found in github.com/{edition.repo} "
            f"at commit {edition.commit[:8]}. The source was moved, renamed or removed."
        ) from None


async def fetch_days(ctx: ImportContext, edition: Edition, kind: str, days: list[int]) -> list[str]:
    """The daily files of a window, a few at a time. A file that fails ends the import:
    a day left out would look like a complete profile."""
    sem = asyncio.Semaphore(PROFILE_FETCH_CONCURRENCY)

    async def one(day: int) -> str:
        async with sem:
            return await fetch_text(ctx, edition, kind, day)

    return await asyncio.gather(*[one(d) for d in days])


# ── MATPOWER column schemas ────────

BUS_COLUMNS = [
    "bus_i", "type", "Pd", "Qd", "Gs", "Bs", "area",
    "Vm", "Va", "baseKV", "zone", "Vmax", "Vmin",
]

GEN_COLUMNS = [
    "bus", "Pg", "Qg", "Qmax", "Qmin", "Vg", "mBase", "status",
    "Pmax", "Pmin", "Pc1", "Pc2", "Qc1min", "Qc1max", "Qc2min", "Qc2max",
    "ramp_agc", "ramp_10", "ramp_30", "ramp_q", "apf",
]

BRANCH_COLUMNS = [
    "fbus", "tbus", "r", "x", "b",
    "rateA", "rateB", "rateC",
    "ratio", "angle", "status", "angmin", "angmax",
]

DCLINE_COLUMNS = [
    "f_bus", "t_bus", "br_status", "Pf", "Pt", "Qf", "Qt", "Vf", "Vt",
    "Pmin", "Pmax", "QminF", "QmaxF", "QminT", "QmaxT", "loss0", "loss1",
]

GENCOST_COLUMNS = [
    "model", "startup", "shutdown", "n", "c2", "c1", "c0",
]

GENTHERMAL_COLUMNS = [
    "type_thermal", "UT", "DT", "inistate", "initialpower",
    "ramp_up", "ramp_down", "startup_limit", "shutdown_limit",
    "startup1", "startup2", "startup3",
    "startupdelay1", "startupdelay2", "startupdelay3",
]


# ── MATPOWER `.m` block parser ────────────────────────────


def extract_scalar(text: str, key: str) -> str:
    """Find the first ``mpc.<key> = <value>;`` and return the right-hand
    side as a string (with surrounding quotes stripped). Raises if missing.
    """
    marker = f"mpc.{key} ="
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith(marker):
            continue
        rhs = line[len(marker):].strip()
        rhs = rhs.removesuffix(";")
        rhs = rhs.strip()
        rhs = rhs.removeprefix("'")
        rhs = rhs.removesuffix("'")
        return rhs
    raise ValueError(f"MATPOWER scalar not found: mpc.{key}")


def extract_block_lines(text: str, key: str) -> list[str]:
    """Find ``mpc.<key> = [ ... ];`` and return the inner lines (everything
    between the opening bracket and the closing ``];``). Returns ``[]`` when
    the block is absent — older case files may not carry ``mpc.dcline`` etc.
    """
    marker = f"mpc.{key} = ["
    start = text.find(marker)
    if start == -1:
        return []
    end = text.find("];", start)
    if end == -1:
        return []
    block = text[start:end]
    block_lines = block.split("\n")
    # Drop the first line — it's the `mpc.<key> = [` line itself.
    return block_lines[1:]


def parse_matrix_lines(lines: list[str]) -> list[dict[str, Any]]:
    """Parse the inner lines of a block into ``{values, comment}`` rows.

    Values are numeric (NaN for unparseable tokens, although real MATPOWER
    files are clean). Comments are everything after the first ``%`` on the
    row's data line.
    """
    rows: list[dict[str, Any]] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("%"):
            continue  # section-level comment, skip

        pct_idx = line.find("%")
        data_part = (line if pct_idx == -1 else line[:pct_idx])
        data_part = data_part.replace(";", " ").strip()
        if not data_part:
            continue
        comment = "" if pct_idx == -1 else line[pct_idx + 1:].strip()

        tokens = data_part.split()
        values: list[float] = []
        for t in tokens:
            try:
                v = float(t)
            except ValueError:
                v = math.nan
            values.append(v if math.isfinite(v) else math.nan)
        rows.append({"values": values, "comment": comment})
    return rows


def parse_matrix(
    lines: list[str], columns: list[str], comment_column: str
) -> list[dict[str, Any]]:
    """Wrap ``parse_matrix_lines`` with a named-column projection so
    downstream code can read ``row["Pmax"]`` instead of ``row["values"][8]``.
    """
    parsed = parse_matrix_lines(lines)
    out: list[dict[str, Any]] = []
    for row in parsed:
        rec: dict[str, Any] = {}
        vals: list[float] = row["values"]
        for i, col in enumerate(columns):
            rec[col] = vals[i] if i < len(vals) else math.nan
        rec[comment_column] = row["comment"]
        out.append(rec)
    return out


# ── Numeric helpers (mirror JS Number(...) || 0 semantics) ───────────────────


def _num(v: Any) -> float:
    """JS ``Number(v) || 0`` — NaN/None/unparseable → 0.0."""
    if v is None or v == "":
        return 0.0
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(f) or f == 0:
        return 0.0
    return f


def _int_str(v: Any) -> str:
    """JS ``String(Number(v))`` for an integer-valued field."""
    return str(round(_num(v)))


# ── Bus location CSV ───────────────────


def _strip_bom(key: str) -> str:
    return key.replace("\ufeff", "").strip()


def _csv_rows(csv_text: str) -> list[dict[str, str]]:
    """The rows of a CSV file, names and values stripped, without a byte-order mark."""
    reader = csv.DictReader(io.StringIO(csv_text))
    rows: list[dict[str, str]] = []
    for raw in reader:
        rec: dict[str, str] = {}
        for k, v in raw.items():
            if k is None:
                continue
            rec[_strip_bom(k)] = ("" if v is None else str(v)).strip()
        rows.append(rec)
    return rows


def _parse_bus_location(csv_text: str) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for row in _csv_rows(csv_text):
        try:
            bus_id = int(float(row.get("bus_id") or row.get("bus_ID") or ""))
        except ValueError:
            continue
        out[bus_id] = {
            "bus_id": bus_id,
            "latitude": _parse_float(row.get("Latitude") or row.get("latitude")),
            "longitude": _parse_float(row.get("Longitude") or row.get("longitude")),
            "name_english": row.get("name_English") or row.get("name_english") or "",
        }
    return out


def _parse_float(v: Any) -> float:
    """JS ``parseFloat`` returning NaN for unparseable values."""
    if v is None or v == "":
        return math.nan
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


# ── Renewable capacity CSV ────────────


def _parse_renewable_csv(csv_text: str, carrier: str) -> list[dict[str, Any]]:
    """The buses with capacity of ``carrier``. A v2 hydropower file also has rows of pumped storage
    (``psh``); those come from the unit table (:func:`_build_storage_units`)."""
    out: list[dict[str, Any]] = []
    for row in _csv_rows(csv_text):
        kind = (row.get("Type") or row.get("gen_type") or carrier).lower()
        if kind == "psh":
            continue
        if kind != carrier:
            raise ValueError(f"KPG193: a {carrier} capacity file has a row of the unknown type {kind!r}")
        bus_id = row.get("bus_ID") or row.get("bus_id") or row.get("bus")
        if not bus_id:
            continue
        # Header is one of: "Pmax [MW]", "Pmax", or "pmax". Find by prefix.
        pmax_key = next(
            (k for k in row if k.lower().startswith("pmax")), None
        )
        pmin_key = next(
            (k for k in row if k.lower().startswith("pmin")), None
        )
        if not pmax_key:
            continue
        pmax = _parse_float(row.get(pmax_key) or "0")
        if not math.isfinite(pmax) or pmax <= 0:
            continue
        p_nom_min = 0.0
        if pmin_key:
            pm = _parse_float(row.get(pmin_key) or "0")
            p_nom_min = pm if math.isfinite(pm) else 0.0
        try:
            bus_str = str(int(float(bus_id)))
        except (TypeError, ValueError):
            continue
        out.append({
            "bus": bus_str,
            "carrier": carrier,
            "p_nom": pmax,
            "p_nom_min": p_nom_min,
        })
    return out


# ── Hourly profiles ──────────────────────────────────────────────────────────
# One CSV per day, long format: rows = (hour 1..24) x (bus 1..193).


def window_notes(filters: dict[str, Any], edition: Edition, window: list[int]) -> list[str]:
    """What of the start and the length the user typed was not used as typed."""
    out: list[str] = []
    asked = str(filters.get("profile_start") or "").strip()
    if asked and date.fromisoformat(asked).year != edition.calendar_year:
        out.append(f"The files carry the calendar year {edition.calendar_year}: the start is the same month and day in that year, not {asked[:4]}.")
    days = int(number(filters, "profile_days", PROFILE_DAYS_DEFAULT))
    if len(window) < days:
        out.append(f"{days} days asked, {len(window)} there: the dataset ends with the year.")
    return out


def _resolve_profile_window(filters: dict[str, Any], edition: Edition) -> list[int]:
    """Map (start date, day count) to the days of the year, which number the daily files.

    The month and day of the start count, the year is the edition's. The window ends with the dataset.
    """
    year = edition.calendar_year
    raw = str(filters.get("profile_start") or f"{year}-01-01").strip()
    asked = date.fromisoformat(raw)
    try:
        start = asked.replace(year=year)
    except ValueError:
        raise ValueError(f"{edition.source} {edition.label}: {year} has no 29 February") from None
    first = min(edition.days, start.timetuple().tm_yday)

    n_days = int(number(filters, "profile_days", PROFILE_DAYS_DEFAULT))
    if n_days < 1:
        raise ValueError(f"Profile length: {n_days} days is no window; at least 1 day.")
    last = min(edition.days, first + n_days - 1)
    return list(range(first, last + 1))


def _snapshot_label(file_index: int, hour: int, year: int) -> str:
    """Snapshot of daily file ``file_index`` (1-based), ``hour`` 1..24, in the calendar ``year``.

    Format ``YYYY-MM-DD HH:00`` (matches the EIA importer): fixed width, so a lexical sort equals
    chronological order, which is what the frontend's fragment merge relies on.
    """
    return (datetime(year, 1, 1) + timedelta(days=file_index - 1, hours=hour - 1)).strftime("%Y-%m-%dT%H:00:00")


def _build_load_profile(
    window: list[int], demand_texts: list[str], year: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Build ``loads-p_set`` and ``loads-q_set`` rows from the daily demand CSVs.

    Columns are ``load_<bus_id>`` (mirrors :func:`_build_loads`). Returns
    ``(p_set_rows, q_set_rows, snapshots)`` with one row per covered snapshot.
    """
    p_by_snap: dict[str, dict[str, float]] = {}
    q_by_snap: dict[str, dict[str, float]] = {}
    snapshots: list[str] = []
    for file_index, text in zip(window, demand_texts):
        for row in _csv_rows(text):
            try:
                hour = int(float(row.get("hour") or ""))
                bus_id = int(float(row.get("bus_id") or ""))
            except (TypeError, ValueError):
                continue
            snap = _snapshot_label(file_index, hour, year)
            if snap not in p_by_snap:
                p_by_snap[snap] = {}
                q_by_snap[snap] = {}
                snapshots.append(snap)
            col = f"load_{bus_id}"
            p_by_snap[snap][col] = _parse_float(row.get("demandP"))
            q_by_snap[snap][col] = _parse_float(row.get("demandQ"))

    snapshots.sort()
    p_rows = [{"snapshot": s, **{c: v for c, v in p_by_snap[s].items()
                                 if math.isfinite(v)}} for s in snapshots]
    q_rows = [{"snapshot": s, **{c: v for c, v in q_by_snap[s].items()
                                 if math.isfinite(v)}} for s in snapshots]
    return p_rows, q_rows, snapshots


def _build_renewable_profile(
    window: list[int],
    renewable_texts: list[str],
    existing_gen_names: set[str],
    year: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build ``generators-p_max_pu`` rows from the daily renewables CSVs.

    Each bus contributes up to three availability series (PV / wind / hydro),
    mapped to the renewable generator names :func:`_build_renewable_generators`
    emits (``gen_solar_<bus>`` / ``gen_wind_<bus>`` / ``gen_hydro_<bus>``). A
    series is only attached when that generator actually exists — buses with no
    nameplate capacity for a carrier have no generator to drive.
    """
    carrier_cols = [
        ("pv_profile_ratio", "solar"),
        ("wind_profile_ratio", "wind"),
        ("hydro_profile_ratio", "hydro"),
    ]
    by_snap: dict[str, dict[str, float]] = {}
    snapshots: list[str] = []
    for file_index, text in zip(window, renewable_texts):
        for row in _csv_rows(text):
            try:
                hour = int(float(row.get("hour") or ""))
                bus_id = int(float(row.get("bus_id") or ""))
            except (TypeError, ValueError):
                continue
            snap = _snapshot_label(file_index, hour, year)
            if snap not in by_snap:
                by_snap[snap] = {}
                snapshots.append(snap)
            for col_key, carrier in carrier_cols:
                gen_name = f"gen_{carrier}_{bus_id}"
                if gen_name not in existing_gen_names:
                    continue
                ratio = _parse_float(row.get(col_key))
                if math.isfinite(ratio):
                    by_snap[snap][gen_name] = max(0.0, min(1.0, ratio))

    snapshots.sort()
    rows = [{"snapshot": s, **by_snap[s]} for s in snapshots]
    return rows, snapshots


# ── PyPSA materialisers ─────────────────────────────────


def _control_from_matpower_type(t: float) -> str:
    # MATPOWER bus.type: 1=PQ, 2=PV, 3=Slack/Reference, 4=Isolated.
    rounded = round(t)
    return {1: "PQ", 2: "PV", 3: "Slack", 4: "Isolated"}.get(rounded, "PQ")


def _build_buses(
    bus_rows: list[dict[str, Any]], locations: dict[int, dict[str, Any]], source: str = "KPG193"
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in bus_rows:
        bus_id = round(_num(row.get("bus_i")))
        loc = locations.get(bus_id)
        lon = loc["longitude"] if loc else math.nan
        lat = loc["latitude"] if loc else math.nan
        out.append({
            "name": str(bus_id),
            "x": (lon if (loc and math.isfinite(lon)) else ""),
            "y": (lat if (loc and math.isfinite(lat)) else ""),
            "v_nom": _num(row.get("baseKV")),
            "carrier": "AC",
            "unit": "kV",
            "control": _control_from_matpower_type(_num(row.get("type"))),
            "v_mag_pu_set": _num(row.get("Vm")),
            "v_mag_pu_min": _num(row.get("Vmin")),
            "v_mag_pu_max": _num(row.get("Vmax")),
            "sub_network": 0,
            "kpg193_bus_id": bus_id,
            "kpg193_name_en": (loc["name_english"] if loc else ""),
            "source": source,
        })
    return out


def _build_loads(
    bus_rows: list[dict[str, Any]],
    demand: dict[int, tuple[float, float]] | None = None,
    source: str = "KPG193",
) -> list[dict[str, Any]]:
    """One load per bus, named ``load_<bus_i>``, also where it is 0. ``demand`` (MW, MVAr by bus)
    takes the place of the case's ``Pd`` / ``Qd`` where those are net of local generation."""
    out: list[dict[str, Any]] = []
    for row in bus_rows:
        bus_id = round(_num(row.get("bus_i")))
        if demand is None:
            p, q = _num(row.get("Pd")), _num(row.get("Qd"))
        elif bus_id in demand:
            p, q = demand[bus_id]
        else:
            raise ValueError(f"{source}: the demand profile has no row for bus {bus_id}")
        # No ``sign`` column: PyPSA's default of -1 means that a load consumes, +1 would feed in.
        out.append({
            "name": f"load_{bus_id}", "bus": str(bus_id), "carrier": "load", "p_set": p, "q_set": q, "source": source,
        })
    return out


def _first_hour_demand(csv_text: str) -> dict[int, tuple[float, float]]:
    """Demand (MW, MVAr) by bus in hour 1 of a daily demand file."""
    return {
        int(float(r["bus_id"])): (_num(r.get("demandP")), _num(r.get("demandQ")))
        for r in _csv_rows(csv_text)
        if int(float(r["hour"])) == 1
    }


def _build_thermal_generators(
    gen_rows: list[dict[str, Any]],
    gencost_rows: list[dict[str, Any]],
    genthermal_rows: list[dict[str, Any]],
    source: str = "KPG193",
    options: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """The thermal units with their costs.

    Algorithm:
        $$ MC(p) = k (c_1 + 2 c_2 p) $$
        ASCII: cost = k * (c1 * p + c2 * p^2)

        k: ``cost_factor``, project currency per unit of the source's currency; c1 (per MWh) and c2 (per MW2h): cost terms of
        the case, c2 only with ``quadratic_costs``; p: output (MW).
    """
    said = options or {}
    factor = number(said, "cost_factor", 1.0)
    committable = said.get("committable") is not False
    # Positional join: each block has the same row count and ordering.
    n = len(gen_rows)
    out: list[dict[str, Any]] = []
    for i in range(n):
        g = gen_rows[i]
        c = gencost_rows[i] if i < len(gencost_rows) else {}
        t = genthermal_rows[i] if i < len(genthermal_rows) else {}
        carrier = (
            _str_or_empty(g.get("gen_fuel"))
            or _str_or_empty(c.get("gencost_fuel"))
            or _str_or_empty(t.get("genthermal_fuel"))
            or ""
        )
        pmax = _num(g.get("Pmax"))
        pmin = _num(g.get("Pmin"))
        out.append({
            "name": f"gen_{i + 1}",
            "bus": _int_str(g.get("bus")),
            "control": "PV",
            "carrier": carrier,
            "p_nom": pmax,
            "p_nom_min": pmin,
            "p_min_pu": (pmin / pmax if pmax > 0 else 0),
            "p_max_pu": (_num(g.get("status")) or 1),
            "p_set": _num(g.get("Pg")),
            "q_set": _num(g.get("Qg")),
            "marginal_cost": _num(c.get("c1")) * factor,
            **({"marginal_cost_quadratic": _num(c.get("c2")) * factor} if said.get("quadratic_costs") else {}),
            # MATPOWER startup / shutdown: currency per start and per stop, in the case's
            # dollars ("1000won = 1$"), like the marginal cost. The source has no
            # investment cost, so there is no capital_cost.
            "start_up_cost": _num(c.get("startup")) * factor,
            "shut_down_cost": _num(c.get("shutdown")) * factor,
            "committable": committable,
            "source": source,
        })
    return out


def _str_or_empty(v: Any) -> str:
    """Mirror JS ``(x as string) || ''`` — only strings pass through."""
    return v if isinstance(v, str) and v else ""


def _build_renewable_generators(
    rows: list[dict[str, Any]], source: str = "KPG193 (renewables CSV)"
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append({
            "name": f"gen_{r['carrier']}_{r['bus']}",
            "bus": r["bus"],
            "control": "PV",
            "carrier": r["carrier"],
            "p_nom": r["p_nom"],
            "p_nom_min": r["p_nom_min"],
            "p_min_pu": 0,
            "p_max_pu": 1,
            "p_set": 0,
            "q_set": 0,
            "marginal_cost": 0,
            "committable": False,
            "source": source,
        })
    return out


def _enrich_branches(
    branch_rows: list[dict[str, Any]],
    buses: list[dict[str, Any]],
    base_mva: float,
) -> list[dict[str, Any]]:
    v_nom_by_bus: dict[str, float] = {}
    for b in buses:
        v_nom_by_bus[str(b["name"])] = _num(b.get("v_nom"))
    out: list[dict[str, Any]] = []
    for i, row in enumerate(branch_rows):
        if _num(row.get("status")) == 0:
            continue  # out-of-service branch (MATPOWER status 0): not part of the network
        bus0 = _int_str(row.get("fbus"))
        bus1 = _int_str(row.get("tbus"))
        v0 = v_nom_by_bus.get(bus0, 0.0)
        v1 = v_nom_by_bus.get(bus1, 0.0)
        ratio = _num(row.get("ratio"))
        angle = _num(row.get("angle"))
        is_transformer = ratio != 0 or angle != 0
        z_base = (v0 * v0) / base_mva if base_mva > 0 else 0.0
        s_nom = _num(row.get("rateA"))
        # PyPSA transformers take x / r / b in per unit on the transformer's own
        # s_nom base, not ohms. Re-base the MATPOWER system-base (baseMVA) p.u.:
        #   x, r: z_pu_snom = z_pu_sys * s_nom / baseMVA
        #   b:    y_pu_snom = y_pu_sys * baseMVA / s_nom   (admittance inverts)
        # rateA = 0 means "unlimited" in MATPOWER; keep the system base then.
        tr_base = s_nom if (s_nom > 0 and base_mva > 0) else base_mva
        z_scale = (tr_base / base_mva) if base_mva > 0 else 1.0
        out.append({
            "name": str(i + 1),
            "bus0": bus0,
            "bus1": bus1,
            "v_nom_0": v0,
            "v_nom_1": v1,
            "is_transformer": is_transformer,
            "s_nom": s_nom,
            "r_pu_snom": _num(row.get("r")) * z_scale,
            "x_pu_snom": _num(row.get("x")) * z_scale,
            "b_pu_snom": (_num(row.get("b")) / z_scale if z_scale > 0 else 0),
            "r_ohm": _num(row.get("r")) * z_base,
            "x_ohm": _num(row.get("x")) * z_base,
            "b_siemens": (_num(row.get("b")) / z_base if z_base > 0 else 0),
            "tap_ratio": (ratio or 1.0),
            "phase_shift": angle,
            "status": _num(row.get("status")),
        })
    return out


def _build_lines(
    branches: list[dict[str, Any]], source: str = "KPG193"
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for b in branches:
        if b["is_transformer"]:
            continue
        out.append({
            "name": b["name"],
            "bus0": b["bus0"],
            "bus1": b["bus1"],
            "type": "",
            "x": b["x_ohm"],
            "r": b["r_ohm"],
            "b": b["b_siemens"],
            "s_nom": b["s_nom"],
            "length": 1,
            "num_parallel": 1,
            "s_max_pu": 1,
            "v_nom": b["v_nom_0"],
            "source": source,
        })
    return out


def _build_transformers(
    branches: list[dict[str, Any]], source: str = "KPG193"
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for b in branches:
        if not b["is_transformer"]:
            continue
        out.append({
            "name": b["name"],
            "bus0": b["bus0"],
            "bus1": b["bus1"],
            "type": "",
            "model": "t",
            "x": b["x_pu_snom"],
            "r": b["r_pu_snom"],
            "g": 0,
            "b": b["b_pu_snom"],
            "s_nom": b["s_nom"],
            "tap_ratio": b["tap_ratio"],
            "tap_side": 0,
            "phase_shift": b["phase_shift"],
            "s_max_pu": 1,
            "source": source,
        })
    return out


def _build_links(
    dcline_rows: list[dict[str, Any]], source: str = "KPG193"
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, row in enumerate(dcline_rows):
        if _num(row.get("br_status")) == 0:
            continue  # out of service, like a branch with status 0
        pmax = _num(row.get("Pmax"))
        pmin = _num(row.get("Pmin"))
        loss1 = _num(row.get("loss1"))
        p_min_pu = max(-1.0, min(0.0, pmin / pmax)) if pmax != 0 else 0.0
        out.append({
            "name": f"dcline_{i + 1}",
            "bus0": _int_str(row.get("f_bus")),
            "bus1": _int_str(row.get("t_bus")),
            "p_nom": pmax,
            "p_min_pu": p_min_pu,
            "efficiency": max(0.0, min(1.0, 1.0 - loss1)),
            "carrier": "DC",
            "source": source,
        })
    return out


# ── What only the later editions have ────────────────────────────────────────


def _in_service_generators(
    generators: list[dict[str, Any]], unit_rows: list[dict[str, str]] | None, source: str
) -> list[dict[str, Any]]:
    """The generators of a case that have capacity, without the case's operating point.

    A retired unit keeps its row with a capacity of 0, so names count the rows and stay the same over the years.
    ``p_set`` / ``q_set`` belong to one hour with net loads, and ``Pmin`` is a limit of operation (``p_min_pu``),
    not of investment (``p_nom_min``). ``unit_rows`` is the generator table, which has the fuel where the case
    has no comments; its rows must be those of the case.
    """
    if unit_rows is not None:
        if len(unit_rows) != len(generators):
            raise ValueError(f"{source}: {len(generators)} generators in the case, {len(unit_rows)} in the generator metadata")
        for g, row in zip(generators, unit_rows, strict=True):
            if g["name"] != f"gen_{_int_str(row.get('gen_id'))}" or g["bus"] != _int_str(row.get("bus_id")):
                raise ValueError(f"{source}: {g['name']} of the case is another unit in the generator metadata")
            g["carrier"] = row.get("gen_type") or g["carrier"]
    return [_without_operating_point(g) for g in generators if g["p_nom"] > 0]


def _without_operating_point(generator: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in generator.items() if k not in ("p_set", "q_set", "p_nom_min")}


def _set_line_lengths(
    branch_rows: list[dict[str, Any]], rows: list[dict[str, Any]], line_rows: list[dict[str, str]] | None, source: str
) -> None:
    """Write the length (km) of the line table on ``rows``; without a table the length is not stated."""
    if line_rows is None:
        for r in rows:
            r.pop("length", None)
        return
    if len(line_rows) != len(branch_rows):
        raise ValueError(f"{source}: {len(branch_rows)} branches in the case, {len(line_rows)} in the line metadata")
    for r in rows:
        line = line_rows[int(r["name"]) - 1]
        if (_int_str(line.get("fbus")), _int_str(line.get("tbus"))) != (r["bus0"], r["bus1"]):
            raise ValueError(f"{source}: branch {r['name']} of the case is another line in the line metadata")
        r["length"] = _num(line.get("length_km"))


def _build_storage_units(
    unit_rows: list[dict[str, str]], group_rows: list[dict[str, str]], source: str, both_ways: bool = False
) -> list[dict[str, Any]]:
    """Pumped storage: one storage unit per ``psh`` row of the unit table, named ``psh_<unit_id>``.

    Algorithm:
        $$h = E_g / \\sum_{u \\in g} P_u, \\quad \\underline{p}_u = -P^{pump}_u / P_u$$
        ASCII: max_hours = E_g / sum(P_u), p_min_pu = -P_pump / P_u

        E_g: energy the group can generate from a full reservoir (MWh, ``available_energy_mwh``), P_u: turbine power
        of a unit (MW), P_pump: pump power (MW). The source states one round-trip efficiency. It is put on pumping, so
        that the stored energy is the energy that can be generated, as the source states it. With ``both_ways`` each way
        gets its square root, and the energy in the reservoir is E_g over the way out, so that E_g can still be generated.
    """
    psh = [r for r in unit_rows if r.get("gen_type", "").lower() == "psh" and _num(r.get("gen_pmax_mw")) > 0]
    power: dict[str, float] = {}
    for r in psh:
        power[r["group_id"]] = power.get(r["group_id"], 0.0) + _num(r.get("gen_pmax_mw"))
    energy = {r["group_id"]: _num(r.get("available_energy_mwh")) for r in group_rows}
    out: list[dict[str, Any]] = []
    for r in psh:
        turbine, pump, efficiency = (_num(r.get(k)) for k in ("gen_pmax_mw", "pump_pmax_mw", "efficiency_ratio"))
        stored = energy.get(r["group_id"], 0.0)
        if min(pump, efficiency, stored) <= 0:
            raise ValueError(f"{source}: pumped-storage unit {r['unit_id']} has no pump power, efficiency or energy")
        out_way = math.sqrt(efficiency) if both_ways else 1
        out.append({
            "name": f"psh_{r['unit_id']}",
            "bus": _int_str(r.get("bus_id")),
            "carrier": "PHS",
            "p_nom": turbine,
            "p_min_pu": -pump / turbine,
            "p_max_pu": 1,
            "max_hours": stored / power[r["group_id"]] / out_way,
            "efficiency_store": efficiency / out_way,
            "efficiency_dispatch": out_way,
            "cyclic_state_of_charge": True,
            "marginal_cost": 0,
            "kpg193_group_id": _int_str(r.get("group_id")),
            "source": source,
        })
    return out


def _hydro_from_units(unit_rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Hydro capacity by bus from the unit table, without pumped storage."""
    by_bus: dict[str, float] = {}
    for r in unit_rows:
        if r.get("gen_type", "").lower() == "hydro":
            bus = _int_str(r.get("bus_id"))
            by_bus[bus] = by_bus.get(bus, 0.0) + _num(r.get("gen_pmax_mw"))
    return [{"bus": b, "carrier": "hydro", "p_nom": p, "p_nom_min": 0.0} for b, p in by_bus.items() if p > 0]


@dataclass(frozen=True)
class Fleet:
    """What the capacity files of an edition give."""

    generators: list[dict[str, Any]]
    storage_units: list[dict[str, Any]]
    notes: list[str]


async def fetch_fleet(ctx: ImportContext, edition: Edition, filters: dict[str, Any] | None = None) -> Fleet:
    """Solar, wind and hydro generators by bus, and the pumped-storage units."""
    rows: list[dict[str, Any]] = []
    notes: list[str] = []
    units = _csv_rows(await fetch_text(ctx, edition, "units")) if "units" in edition.paths else []
    for carrier in ("solar", "wind", "hydro"):
        found = _parse_renewable_csv(await fetch_text(ctx, edition, carrier), carrier)
        if carrier == "hydro" and edition.hydro_from_units:
            stated = sum(r["p_nom"] for r in found)
            found = _hydro_from_units(units)
            notes.append(
                f"Hydro is {sum(r['p_nom'] for r in found):,.0f} MW from the hydropower unit table. The capacity file "
                f"states {stated:,.0f} MW, with capacity at pumped-storage plants, so it would count those twice."
            )
        rows.extend(found)
    source = edition.source
    generators = [_without_operating_point(g) for g in _build_renewable_generators(rows, f"{source} (renewables CSV)")]
    if not edition.operating_point_case:
        return Fleet(generators, [], notes)
    groups = _csv_rows(await fetch_text(ctx, edition, "groups"))
    both_ways = (filters or {}).get("storage_losses") == "both"
    storage = _build_storage_units(units, groups, source, both_ways)
    notes.append(
        f"Pumped storage: {len(storage)} units, {sum(s['p_nom'] for s in storage):,.0f} MW of turbines, "
        f"{sum(s['p_nom'] * s['max_hours'] for s in storage):,.0f} MWh in the reservoirs. The round-trip efficiency is "
        f"{'split evenly over pumping and generation' if both_ways else 'put on pumping'}, and "
        "the level at the end of the horizon equals the level at its start (the source states no starting level)."
    )
    if edition.hydro_from_units:
        notes.append(
            "The capacity files have one wind capacity per bus and none for offshore wind, so the offshore ratio of the "
            "profiles is not used."
        )
    return Fleet(generators, storage, notes)


# ── What the four dataset modules share ──────────────────────────────────────


def dataset_meta(
    source: Source,
    dataset: str,
    *,
    name: str,
    short_name: str,
    category: str,
    subcategory: str,
    description: str,
    targets: list[str],
    filters: list[Filter],
    depends_on: tuple[str, ...] = (),
) -> DatabaseMeta:
    """The registry entry of one of the four datasets of ``source``."""
    return DatabaseMeta(
        id=f"{source.id_prefix}_{dataset}",
        name=f"{source.source_label}: {name}",
        short_name=short_name,
        source_id=source.source_id,
        source_label=source.source_label,
        depends_on=[f"{source.id_prefix}_{d}" for d in depends_on],
        category=category,
        subcategory=subcategory,
        license="ODbL 1.0",
        homepage=source.homepage,
        version_hint=source.version_hint,
        description=description,
        targets=targets,
        available=True,
        country_coverage=["KOR"],
        requires_secrets=[],
        filters=filters,
    )


def provenance(result: FetchResult, **more_counts: Any) -> Provenance:
    """The provenance row of a fetched dataset: which edition, and the rows per sheet."""
    counts = {k: len(v) for k, v in result.payload["sheets"].items()} | more_counts
    return Provenance(
        database_id=result.database_id,
        country_iso=result.region.country_iso,
        country_name=result.region.country_name,
        filters_json=json.dumps(result.filters, sort_keys=True, default=str),
        convert_options_json=json.dumps({"version": result.payload["edition"]}, sort_keys=True),
        fetch_timestamp=datetime.now(UTC).isoformat(timespec="seconds"),
        row_counts_json=json.dumps(counts, sort_keys=True, default=str),
    )
