"""Write the table part of docs/market-exchange.md from backend/app/market/exchange/tables.json."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
START, END = "<!-- tables:start -->", "<!-- tables:end -->"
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


def main() -> None:
    path = DOCS / "market-exchange.md"
    text = path.read_text(encoding="utf-8")
    head, rest = text.split(START)
    path.write_text(f"{head}{START}\n\n{tables_text()}\n{END}{rest.split(END)[1]}", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
