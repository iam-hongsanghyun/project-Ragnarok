"""The rules of companies: what the connected pack offers, what the project states, which row holds for whom, and what is missing."""

from __future__ import annotations

import re
from typing import Any

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

ExchangeError = use("exchange.ExchangeError")
pack = use("market_clock.pack")
KINDS = use("market_clock.KINDS")
is_on = use("rules.is_on")
text = use("rules.text")
types = use("rules.types")

RULES, VALUES, DOCUMENTS = "RAGNAROK_SimRules", "RAGNAROK_SimRuleValues", "RAGNAROK_SimRuleDocuments"
#: The name of a list in the pack's answer: ``markup/1, markup/2, ...``.
_LIST = re.compile(r"^(.+)/1, \1/2, \.\.\.$")


def offered(sheets: Tables) -> tuple[dict[str, dict[str, Any]], list[Row], str | None]:
    """The rules of the connected pack with what each asks, what the project's rules lack, and why there is no pack (``None``: there is).

    A rule has ``rule``, ``decision``, ``about``, ``source``, ``values`` (``name``, ``unit``: those it may be in, ``many``, ``about``) and
    ``reads`` (what it takes from other tables: ``kind``, ``name``, ``unit``, ``table``, ``about``).
    """
    try:
        said = pack.market_rules(sheets)
    except ExchangeError as exc:
        return {}, [], str(exc)
    found = {r["rule"]: r | {"values": [], "reads": []} for r in said["rules"]}
    for a in said["asks"]:
        if a["kind"] == "value":
            many = _LIST.match(a["name"])
            found[a["rule"]]["values"].append({"name": many[1] if many else a["name"], "unit": a["unit"].split(" or "), "many": bool(many), "about": a["about"]})
        else:
            found[a["rule"]]["reads"].append({k: a[k] for k in ("kind", "name", "unit", "table", "about")})
    return found, said["missing"], None


def rule_row(sheets: Tables, whom: str, stage: str, decision: str) -> tuple[int, Row] | None:
    """The row (from 1) of ``RAGNAROK_SimRules`` that is stated for exactly this name."""
    return next(((i, r) for i, r in enumerate(sheets.get(RULES, []), start=1)
                 if (text(r.get("applies_to")), text(r.get("stage")), text(r.get("decision"))) == (whom, stage, decision)), None)


def value_rows(sheets: Tables, whom: str, decision: str, name: str, many: bool = False) -> list[tuple[int, Row]]:
    """The rows of ``RAGNAROK_SimRuleValues`` with a value of exactly this name; ``many``: those of the list ``name/...``."""
    return [(i, r) for i, r in enumerate(sheets.get(VALUES, []), start=1) if text(r.get("applies_to")) == whom and text(r.get("decision")) == decision
            and (text(r.get("name")).startswith(f"{name}/") if many else text(r.get("name")) == name)]


def _held(sheets: Tables, found: dict[str, dict[str, Any]], actor: str, kind: str, stage: str, decision: str) -> dict[str, Any] | None:
    """What an actor decides by, and the values that hold for it: its own row before its type's, and each value by itself."""
    who = ((actor, "actor"), (kind, "type"))
    row, by = next(((r, by) for name, by in who if name and (r := rule_row(sheets, name, stage, decision))), (None, None))
    if row is None:
        return None
    index, stated = row
    rule = text(stated.get("rule"))
    values = []
    for ask in found.get(rule, {}).get("values", ()):
        rows, whose = next(((rs, by) for name, by in who if name and (rs := value_rows(sheets, name, decision, ask["name"], ask["many"]))), ([], None))
        values.append({"name": ask["name"], "many": ask["many"], "by": whose,
                       "rows": [{"row": i, "name": text(r.get("name")), "value": r.get("value"), "unit": r.get("unit")} for i, r in rows]})
    return {"actor": actor, "type": kind, "stage": stage, "decision": decision, "row": index, "by": by, "rule": rule, "active": is_on(stated),
            "order": stated.get("order"), "values": values}


def companies(sheets: Tables) -> dict[str, Any]:
    """The rules companies can decide by and those they do decide by.

    Returns:
        ``connected`` and ``why`` (what is not connected), ``decisions`` (``stage``, ``decision``), ``rules`` (:func:`offered`), ``whom`` (every type and
        actor), ``held`` (what holds for each actor), ``stated`` (the rows of the two sheets with their number) and ``missing`` (in the pack's words).
    """
    found, lacks, why = offered(sheets)
    kinds = types(sheets)
    held = [h for actor, kind in kinds.items() for stage, decisions in KINDS.items() for decision in decisions
            if (h := _held(sheets, found, actor, kind, stage, decision))]
    return {
        "connected": why is None, "why": why,
        "decisions": [{"stage": s, "decision": d} for s, ds in KINDS.items() for d in ds],
        "rules": list(found.values()),
        "whom": [{"name": k, "kind": "type"} for k in dict.fromkeys(filter(None, kinds.values()))] + [{"name": a, "kind": "actor", "type": k} for a, k in kinds.items()],
        "held": held,
        "stated": {sheet: [{"row": i, **r} for i, r in enumerate(sheets.get(sheet, []), start=1)] for sheet in (RULES, VALUES)},
        "missing": [pack.lack(r) for r in lacks],
    }
