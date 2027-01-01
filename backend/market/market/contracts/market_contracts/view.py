"""The sheets of contracts, offers, obligations and certificates with what each column is for, and what is wrong or missing in each row."""

from __future__ import annotations

import json
import math
from functools import cache
from pathlib import Path
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..contract_terms import read as terms_of
from .ranges import names

OUTSIDE = use("exchange.OUTSIDE")
ExchangeError = use("exchange.ExchangeError")
check = use("exchange.check")
unfit_cells = use("exchange.unfit_cells")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
PLANT_SHEETS = use("exchange.PLANT_SHEETS")
listed_numbers = use("exchange.listed_numbers")
types = use("exchange.types")
entry = use("exchange.entry")
check_year = use("support.check_year")
obligation_of = use("support.obligation_of")
unit_of = use("market_ledger.unit_of")

MARKET = "RAGNAROK_SimMarket"
RULES = ("ppa_price_rule", "ppa_seller_share", "certificate_price_rule", "certificate_price")


@cache
def sheets() -> dict[str, dict[str, Any]]:
    """The sheets by their short name (``contracts``, ``tariffs``, ``offers``, ``obligations``, ``certificates``), with a field per column."""
    return fields_of(Path(__file__).parent / "sheets.json")


@cache
def fields_of(file: Path) -> dict[str, dict[str, Any]]:
    """The sheets of a file by their short name, each field with whether its column is needed."""
    out = {}
    for s in json.loads(file.read_text(encoding="utf-8")):
        table = definitions()[s["sheet"]]
        need = {c["name"]: c["need"] == "yes" for c in table["columns"]}
        out[s["id"]] = s | {"key": table["key"], "fields": [f | {"need": need[f["name"]]} for f in s["fields"]]}
    return out


def named(tables: Tables) -> dict[str, list[str]]:
    """What the names in a cell can be, by the ``from`` of its field."""
    def column(table: str, name: str) -> list[str]:
        return [str(r[name]) for r in tables.get(table) or [] if not is_blank(r.get(name))]

    actors = column("RAGNAROK_SimActors", "actor")
    who = [*actors, *column("RAGNAROK_SimActors", "type")]
    generators, projects = column("generators", "name"), column("RAGNAROK_SimProjects", "project")
    plants = [n for s in PLANT_SHEETS for n in column(s, "name")]
    carriers = [*column("generators", "carrier"), *column("links", "carrier"), *column("RAGNAROK_SimProjects", "carrier")]
    found = {
        "who": who, "parties": [*who, "all", OUTSIDE], "buyers": [*who, OUTSIDE], "receivers": [*actors, OUTSIDE], "sites": column("RAGNAROK_SimSites", "site"),
        "things": [*projects, *plants, *column("RAGNAROK_SimDemands", "demand")], "supply": [*projects, *generators],
        "tariffs": [str(r["contract"]) for r in tables.get("RAGNAROK_SimContracts") or [] if r.get("kind") == "tariff" and not is_blank(r.get("contract"))],
        "carriers": carriers, "grantees": ["all", *who, *projects, *plants, *carriers],
    }
    return {k: list(dict.fromkeys(v)) for k, v in found.items()}


def cell(field: dict[str, Any], value: Any, known: dict[str, list[str]]) -> Any:
    """A value as the sheet holds it, or why it does not fit its column.

    Raises:
        ExchangeError: It does not fit.
    """
    name, kind = field["name"], field["kind"]
    if is_blank(value) or not str(value).strip():
        return None
    said = str(value).strip()
    if kind in ("number", "year"):
        try:
            number = float(said)
            if isinstance(value, bool) or not math.isfinite(number):
                raise ValueError
        except ValueError:
            raise ExchangeError(f"{name}: {value!r} is not a number") from None
        if kind == "year" and not number.is_integer():
            raise ExchangeError(f"{name}: {said} is not a whole number")
        bounds = []
        if "least" in field:
            bounds.append((f"{field['least']:g} or more", number >= field["least"]))
        if "most" in field:
            bounds.append((f"{field['most']:g} or less", number <= field["most"]))
        if "above" in field:
            bounds.append((f"above {field['above']:g}", number > field["above"]))
        if not all(fits for _, fits in bounds):
            raise ExchangeError(f"{name}: {number:g} must be {' and '.join(b for b, _ in bounds)}")
        return int(number) if kind == "year" else number
    if kind == "list":
        listed_numbers(said, name, int(field["least"]), int(field["most"]))
    if kind == "choice" and said not in (allowed := [c["value"] for c in field["choices"]]):
        if name in ("price_unit", "quantity_unit") and unit_of(said) in {unit_of(a) for a in allowed}:
            return said  # the same unit in other words
        raise ExchangeError(f"{name}: {said} is not one of {', '.join(allowed)}")
    if kind in ("name", "names"):
        parts = names(said) if kind == "names" else (said,)
        if lost := [p for p in parts if p not in known[field["from"]]]:
            raise ExchangeError(f"{name}: there is no {', '.join(lost)}")
        return ", ".join(parts)
    return said


def unfit(sheet: dict[str, Any], row: Row, known: dict[str, list[str]]) -> list[str]:
    """The columns of a row that are blank and needed, or hold what they cannot."""
    out = [f"{f['name']} is blank" for f in sheet["fields"] if f["need"] and is_blank(row.get(f["name"]))]
    for f in sheet["fields"]:
        try:
            cell(f, row.get(f["name"]), known)
        except ExchangeError as why:
            out.append(str(why))
    return out


def wrong_in(sheet: dict[str, Any], i: int, row: Row, tables: Tables, known: dict[str, list[str]]) -> list[str]:
    """What does not fit in a row, and what it still needs."""
    if out := unfit(sheet, row, known):
        return out
    try:
        if sheet["id"] in ("contracts", "offers"):
            terms_of(row, i, table=sheet["sheet"])
            if not is_blank(row.get("quantity")) and is_blank(row.get("quantity_unit")):
                out.append("quantity_unit is blank (quantity is stated)")
        elif sheet["id"] == "obligations":
            obligation_of(i, row, types(tables))
    except ExchangeError as why:
        out.append(str(why).removeprefix(f"{sheet['sheet']}, row {i}: "))
    return out


def _rules(tables: Tables) -> list[dict[str, Any]]:
    """The rules of the market that these sheets need, with every value stated; they are changed with the other rules of the market."""
    return [{"name": n, "about": entry(n)["about"], "stated": [{"value": r.get("value"), "from_date": r.get("from_date")} for r in tables.get(MARKET) or [] if r.get("name") == n]}
            for n in RULES]


def _problems(tables: Tables, year: int | None) -> list[str]:
    """What concerns more than one row."""
    out = []
    for s in sheets().values():
        rows = tables.get(s["sheet"]) or []
        if all(not is_blank(r.get(f["name"])) for r in rows for f in s["fields"] if f["need"]):
            try:
                check(s["sheet"], rows)
            except ExchangeError as why:
                out += [str(why)] if str(why) not in unfit_cells(s["sheet"], rows) else []  # a cell that does not fit is said by its row
    if year is not None:
        try:
            check_year(tables, year)
        except (ExchangeError, KeyError) as why:
            out += [str(why)] if isinstance(why, ExchangeError) else []
    if tables.get("RAGNAROK_SimPpaOffers") and not any(r.get("name") == "ppa_price_rule" for r in tables.get(MARKET) or []):
        out.append(f"{MARKET}: no row named ppa_price_rule, so no partners are found for the PPAs that may be signed")
    return out


def _notes(tables: Tables) -> list[str]:
    """What the rows do that they do not say."""
    rows, out = tables.get("RAGNAROK_SimContracts") or [], []
    other = {m for r in rows if not is_blank(r.get("price_unit")) and (m := str(r["price_unit"]).split("/")[0].strip()) not in ("currency", "MWh", "MW")}
    if other:
        out.append(f"price_unit names {', '.join(sorted(other))}. Every price is read as money of the project's currency; nothing is converted.")
    by_hour = {str(r.get("contract")) for r in tables.get("RAGNAROK_SimTariffs") or []}
    if fixed := [str(r["contract"]) for r in rows if str(r.get("contract")) in by_hour and not is_blank(r.get("escalation"))]:
        out.append(f"escalation of {', '.join(fixed)} is not used: the prices are those of Tariffs by hour, which state their own years.")
    stands = {str(a.get("asset")) for a in tables.get("state_assets") or [] if a.get("status") != "retired"}
    if tables.get("RAGNAROK_SimPpaOffers") and (both := [n for p in tables.get("RAGNAROK_SimProjects") or [] if (n := str(p.get("project"))) in stands]):
        out.append(f"{', '.join(both)}: a part stands under the name of the project, so a new PPA is judged for that part alone and not for what may still be built.")
    if silent := [str(i) for i, r in enumerate(tables.get("RAGNAROK_SimCertificates") or [], start=1) if "ask_price" in r and is_blank(r["ask_price"])]:
        out.append(f"ask_price is blank in row {', '.join(silent)} of Certificates: at a stated price they are offered at 0.")
    return out


def contracts(tables: Tables, year: int | None = None) -> dict[str, Any]:
    """Every sheet with its fields and rows, the names a cell can hold, the market rules they need and what is wrong."""
    known = named(tables)
    return {
        "year": year, "names": known, "rules": _rules(tables), "problems": _problems(tables, year), "notes": _notes(tables),
        "sheets": [s | {"rows": [{"row": i, "values": {f["name"]: r.get(f["name"]) for f in s["fields"] if not is_blank(r.get(f["name"]))}, "wrong": wrong_in(s, i, r, tables, known)}
                                 for i, r in enumerate(tables.get(s["sheet"]) or [], start=1)]} for s in sheets().values()],
    }
