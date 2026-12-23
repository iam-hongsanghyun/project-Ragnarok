"""Write the table of formulas and references in docs/ALGORITHM.md from backend/app/market/project_finance/formulas.py."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.market.project_finance.formulas import registry

DOC = ROOT / "docs" / "ALGORITHM.md"
START, END = "<!-- finance-formulas:start -->", "<!-- finance-formulas:end -->"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def formulas_text() -> str:
    """The formulas with their references as Markdown, in the order of the registry."""
    data = registry()
    out = ["| Formula | Kind | References (what was seen, what it supports) |", "|---|---|---|"]
    sources: dict[str, str] = {}
    for f in data["formulas"]:
        said = [f"{r['authors']} {r['year'] or ''}".strip() + f" ({r['seen']}): {r['supports']}" for r in f["references"]]
        if f["no_reference"]:
            said.append(f"No reference found: {f['no_reference']}")
        out.append(f"| **{_cell(f['name'])}** `{_cell(f['formula'])}` | {f['kind']} | {_cell('<br>'.join(said))} |")
        for r in f["references"]:
            year = f" ({r['year']})" if r["year"] else ""
            sources[r["url"]] = f"- {r['authors']}{year}. {r['title']}. {r['in']}. <{r['url']}> [{r['seen']}]"
    return "\n".join([*out, "", "`opened`: the text was read. `record`: only the bibliographic record was confirmed.", "", *sources.values()])


def with_formulas(text: str) -> str:
    """The document with its table written anew."""
    head, rest = text.split(START)
    return f"{head}{START}\n\n{formulas_text()}\n\n{END}{rest.split(END)[1]}"


if __name__ == "__main__":
    DOC.write_text(with_formulas(DOC.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
