"""Write the parts of docs/market-exchange.md that come from backend/app/market/exchange: the tables (tables.json) and the names of
RAGNAROK_SimMarket (market_names.json)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.market.exchange.market_names import groups  # noqa: E402
from backend.app.market.market_rules.view import listed  # noqa: E402

DOCS = ROOT / "docs"
START, END = "<!-- tables:start -->", "<!-- tables:end -->"
NAMES_START, NAMES_END = "<!-- market-names:start -->", "<!-- market-names:end -->"
PARTS = {
    "input": "사용자가 넣는 표 (프로젝트에 저장)",
    "state": "상태 (Ragnarok이 보관하고 차례마다 넘김)",
    "request": "Ragnarok이 묻는 표",
    "answer": "팩이 답하는 표",
    "result": "Ragnarok이 남기는 결과",
}


def tables_text() -> str:
    """The tables as Markdown, in the order of their parts."""
    tables = json.loads((ROOT / "backend/app/market/exchange/tables.json").read_text(encoding="utf-8"))
    out: list[str] = []
    for part, title in PARTS.items():
        out += [f"### {title}", ""]
        for t in (t for t in tables if t["part"] == part):
            out += [f"#### `{t['name']}`", "", f"한 줄: {t['row']}. 키: {', '.join(f'`{k}`' for k in t['key'])}", "",
                    "| 열 | 단위 | 필요 | 뜻 |", "|---|---|---|---|"]
            out += [f"| `{c['name']}` | {c['unit']} | {'예' if c['need'] == 'yes' else ''} | {c['meaning']} |" for c in t["columns"]]
            out.append("")
    return "\n".join(out)


def names_text() -> str:
    """The names of RAGNAROK_SimMarket as a Markdown table, group by group."""
    out = ["| 묶음 | 이름 | 단위 | 필요 | 값 |", "|---|---|---|---|---|"]
    for g in groups():
        for e in (e for e in listed().values() if e["group"] == g["group"]):
            words = [*(f"`{c['value']}`: {c['meaning']}." for c in e.get("choices", ())), *(["`yes`, `no`."] if e["kind"] == "yesno" else [])]
            blank = [f"{e['blank']}."] if e.get("blank") else []
            out.append(f"| {g['meaning']} | `{e['name']}` | {e['unit']} | {'예' if e.get('need') else ''} | {' '.join([e['meaning'], *words, *blank])} |")
    return "\n".join(out)


def text_of(text: str) -> str:
    """The document with both parts written again."""
    for start, end, part in ((NAMES_START, NAMES_END, names_text()), (START, END, tables_text())):
        head, rest = text.split(start)
        text = f"{head}{start}\n\n{part}\n{end}{rest.split(end)[1]}"
    return text


def main() -> None:
    path = DOCS / "market-exchange.md"
    path.write_text(text_of(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
