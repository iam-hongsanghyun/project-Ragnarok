"""Write the parts of docs/market-exchange.md that come from backend/app/market/exchange: the tables (tables.json), the names of
RAGNAROK_SimMarket (market_names.json) and the instruments of RAGNAROK_SimPolicies (policy_instruments.json)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.market.exchange.market_names import groups
from backend.app.market.exchange.policy_instruments import blocks, needed
from backend.app.market.exchange.policy_instruments import listed as instruments
from backend.app.market.market_rules.market_view import listed

DOCS = ROOT / "docs"
START, END = "<!-- tables:start -->", "<!-- tables:end -->"
NAMES_START, NAMES_END = "<!-- market-names:start -->", "<!-- market-names:end -->"
POLICY_START, POLICY_END = "<!-- policy-instruments:start -->", "<!-- policy-instruments:end -->"
PARTS = {
    "input": "Tables the user fills in (saved in the project)",
    "state": "State (kept by Ragnarok and passed on at each step)",
    "request": "Tables Ragnarok asks with",
    "answer": "Tables the pack answers with",
    "result": "Results Ragnarok keeps",
}


def tables_text() -> str:
    """The tables as Markdown, in the order of their parts."""
    tables = json.loads((ROOT / "backend/app/market/exchange/tables.json").read_text(encoding="utf-8"))
    out: list[str] = []
    for part, title in PARTS.items():
        out += [f"### {title}", ""]
        for t in (t for t in tables if t["part"] == part):
            out += [f"#### `{t['name']}`", "", f"One row: {t['row']}. Key: {', '.join(f'`{k}`' for k in t['key'])}", "",
                    "| Column | Unit | Needed | Meaning |", "|---|---|---|---|"]
            out += [f"| `{c['name']}` | {c['unit']} | {'yes' if c['need'] == 'yes' else ''} | {c['meaning']} |" for c in t["columns"]]
            out.append("")
    return "\n".join(out)


def names_text() -> str:
    """The names of RAGNAROK_SimMarket as a Markdown table, group by group."""
    out = ["| Group | Name | Unit | Needed | Value |", "|---|---|---|---|---|"]
    for g in groups():
        for e in (e for e in listed().values() if e["group"] == g["group"]):
            words = [*(f"`{c['value']}`: {c['meaning']}." for c in e.get("choices", ())), *(["`yes`, `no`."] if e["kind"] == "yesno" else [])]
            blank = [f"{e['blank']}."] if e.get("blank") else []
            out.append(f"| {g['meaning']} | `{e['name']}` | {e['unit']} | {'yes' if e.get('need') else ''} | {' '.join([e['meaning'], *words, *blank])} |")
    return "\n".join(out)


def instruments_text() -> str:
    """The instruments of RAGNAROK_SimPolicies as a Markdown table, group by group."""
    groups = {g["group"]: g["meaning"] for g in instruments()["groups"]}
    group_of = {b["block"]: groups[b["group"]] for b in instruments()["blocks"]}
    out = ["| Group | Name | Unit | Goes with | Effect |", "|---|---|---|---|---|"]
    for e in instruments()["instruments"]:
        others = [n for n in needed(e["block"], from_risk=False) if n != e["name"]] if len(blocks()[e["block"]]) > 1 else []
        units = " or ".join(f"`{u}`" for u in e["units"])
        out.append(f"| {group_of[e['block']]} | `{e['name']}` | {units} | {', '.join(f'`{n}`' for n in others)} | {e['meaning']} |")
    return "\n".join(out)


def text_of(text: str) -> str:
    """The document with its three parts written again."""
    for start, end, part in ((NAMES_START, NAMES_END, names_text()), (POLICY_START, POLICY_END, instruments_text()), (START, END, tables_text())):
        head, rest = text.split(start)
        text = f"{head}{start}\n\n{part}\n{end}{rest.split(end)[1]}"
    return text


def main() -> None:
    path = DOCS / "market-exchange.md"
    path.write_text(text_of(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
