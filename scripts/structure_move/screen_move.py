"""Move folders of the screen to the folders of the menu, and change every reference to them.

``MOVES`` is the whole plan: old folder -> new folder, both below ``frontend/Ragnarok_default/src/``. Run from the repository root::

    python scripts/structure_move/screen_move.py          # shows what would change
    python scripts/structure_move/screen_move.py --apply  # moves, rewrites and stages

Ids of functions and tabs (``policy/carbon``) stay: saved projects hold them. So an address is changed only where it is an import, or where it names a
file that is there. One run only, as ``menu_move.py``: an old folder and a new one can have the same name.
"""
from __future__ import annotations

import posixpath
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = "frontend/Ragnarok_default/src"
MOVES = {
    **{part: f"component/{part}" for part in ("network", "generation", "renewables", "storage", "demand")},
    "market": "market/market", "policy": "market/policy", "structure": "market/structure",
    "results": "results/results", "analysis": "results/analysis",
    "model/files": "file/files", "model/composites": "component/composites",
}
#: How the menus name them: "Policy → Carbon" becomes "Market → Policy → Carbon".
GROUP_OF = {
    **{part: "Component" for part in ("Network", "Generation", "Renewables", "Storage", "Demand")},
    "Market": "Market", "Policy": "Market", "Structure": "Market", "Results": "Results", "Analysis": "Results",
}
FUNCTIONS = ("Reduction|Line rating|Security|Outages|Expansion|Plants|Retirement|Siting|Forecast|Flexible|EV|Power-to-X|Fuel|Rules|Companies|Reserves|Capacity|Contracts|"
             "Carbon|Limits|Support|Constraints|Horizon|Stages|Day-ahead|History|Analytics|Reporting|Reliability|Prices|Company|Bidding|Climate risk")
#: History, and scripts that name old folders on purpose.
SKIP = ("build/", "scripts/structure_move/", "docs/structure-map")
SUFFIXES = {".py", ".md", ".txt", ".json", ".yml", ".yaml", ".sh", ".ps1", ".js", ".mjs", ".toml", ".ts", ".tsx", ".css"}

_OLD = "|".join(sorted(map(re.escape, MOVES), key=len, reverse=True))
AT_START = re.compile(rf"^({_OLD})(?=/|$)")
SPECIFIER = re.compile(r"""(\bfrom\s+|\bimport\s+|\bimport\(\s*|\brequire\(\s*|\bjest\.\w+(?:<[^(]*>)?\(\s*|@import\s+)(['"])([^'"\n]+)\2""")
ADDRESS = re.compile(rf"(?<![\w-])src/({_OLD})(?![\w-])")
BARE = re.compile(rf"(?<![\w/.@-])(?:{_OLD})/[\w./-]*\w")
MENU = re.compile(rf"(?<![→>] )\b({'|'.join(GROUP_OF)})( ?(?:→|>) ?)(?=(?:{FUNCTIONS})\b)")
FILES_MENU = re.compile(r"\bModel( ?(?:→|>) ?)(Files|All composites)\b")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")


def inside(path: str) -> str:
    """The new path of a file or folder given from ``src`` on."""
    return AT_START.sub(lambda m: MOVES[m[1]], path)


def moved(path: str) -> str:
    return f"{SRC}/{inside(path[len(SRC) + 1:])}" if path.startswith(f"{SRC}/") else path


def rewrite(path: str, text: str, screen: set[str], server: set[str]) -> tuple[str, Counter[str]]:
    counts: Counter[str] = Counter()
    here = path[len(SRC) + 1:] if path.startswith(f"{SRC}/") else None

    def specifier(m: re.Match[str]) -> str:
        name = m[3]
        if name.startswith("."):
            old = posixpath.normpath(posixpath.join(posixpath.dirname(here or ""), name))
            now = posixpath.normpath(posixpath.join(posixpath.dirname(inside(here or "")), name))
            if inside(old) == now:
                return m[0]
            new = f"./{inside(old)}" if path.endswith(".css") else inside(old)
        else:
            new = inside(name)
        counts["import"] += new != name
        return f"{m[1]}{m[2]}{new}{m[2]}"

    def bare(m: re.Match[str]) -> str:
        name = m[0]
        if not any(name + end in screen for end in ("", ".ts", ".tsx")) or name in server:
            return name
        counts["file in text"] += 1
        return inside(name)

    def menu(m: re.Match[str]) -> str:
        counts["name of a menu"] += 1
        return f"{GROUP_OF[m[1]]}{m[2]}{m[0]}"

    def files_menu(m: re.Match[str]) -> str:
        counts["name of a menu"] += 1
        return f"{'File' if m[2] == 'Files' else 'Component'}{m[1]}{m[2]}"

    if here is not None:
        text = SPECIFIER.sub(specifier, text)
    lines = []
    for line in text.splitlines(keepends=True):
        line, n = ADDRESS.subn(lambda m: f"src/{MOVES[m[1]]}", line)
        counts["path in text"] += n
        if not (here is not None and SPECIFIER.search(line)):
            line = BARE.sub(bare, line)
        if (here is not None or path.endswith(".md")) and path not in ("docs/TODO.md", "docs/module-map.md"):
            line = FILES_MENU.sub(files_menu, MENU.sub(menu, line))
        lines.append(line)
    return "".join(lines), +counts


def main(apply: bool) -> None:
    tracked = [path for path in git("ls-files", "-z").split("\0") if path]
    assert not (ROOT / SRC / "component").exists(), "moved already"
    screen = {path[len(SRC) + 1:] for path in tracked if path.startswith(f"{SRC}/")}
    server = {path[len("backend/"):] for path in tracked if path.startswith("backend/")}
    total: Counter[str] = Counter()
    files: Counter[str] = Counter()
    texts: dict[str, bytes] = {}
    outside: list[str] = []
    for path in tracked:
        if path.startswith(SKIP) or Path(path).suffix not in SUFFIXES or not (ROOT / path).is_file():
            continue
        raw = (ROOT / path).read_bytes().decode("utf-8", "surrogateescape")
        text, counts = rewrite(path, raw, screen, server)
        total += counts
        files.update(counts.keys())
        if text != raw:
            texts[moved(path)] = text.encode("utf-8", "surrogateescape")
            if not path.startswith(f"{SRC}/"):
                outside.append(path)
    pairs = [(path, moved(path)) for path in tracked if moved(path) != path]
    print(f"{len(pairs)} files move; {len(texts)} files change")
    for kind, count in total.most_common():
        print(f"  {kind}: {count} in {files[kind]} files")
    print(f"{len(outside)} files outside of the screen change:", *outside, sep="\n  ")
    if not apply:
        return
    for old, new in pairs:
        (ROOT / new).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / old).replace(ROOT / new)
    for path, data in texts.items():
        (ROOT / path).write_bytes(data)
    for folder in sorted({parent for old, _ in pairs for parent in (ROOT / old).parents if ROOT / SRC in parent.parents}, reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    git("add", "-A", "--", SRC, *outside)


if __name__ == "__main__":
    main("--apply" in sys.argv[1:])
