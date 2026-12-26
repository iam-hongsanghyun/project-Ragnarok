"""Move folders of the backend to the folders of the menu, and change every reference to them.

``MOVES`` is the whole plan: old folder -> new folder, both below ``backend/``. The tests of a part move the same way. Run from the repository root::

    python scripts/structure_move/menu_move.py          # shows what would change
    python scripts/structure_move/menu_move.py --apply  # moves, rewrites and stages

Names in ``hook_registry/table.py`` stay; only the places behind them change. The screen has a script of its own, ``screen_move.py``, so ``frontend/`` is left alone. One run only:
an old folder and a new one can have the same name (``market``), so a second run would move again; the script stops when a new folder is there.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOP = "backend"
MOVES = {
    **{part: f"component/{part}" for part in ("network", "generation", "renewables", "storage", "demand")},
    "market": "market/market", "policy": "market/policy", "structure": "market/structure",
    "results": "results/results", "analysis": "results/analysis",
    "model/files": "file/files",
}
#: The new top folders: what the docstring of each says.
GROUPS = {
    "component": "Component menu: the network and what is connected to it.",
    "market": "Market menu: prices and companies, policy, and how the problem is solved.",
    "results": "Results menu: stored runs and the studies on them.",
    "file": "File menu: files a model comes from and goes to.",
}
#: Text that names old folders on purpose, or belongs to a part that is not moved here.
SKIP = ("frontend/", "build/", ".claude/", ".codex/", "scripts/structure_move/", "docs/structure-map.tsv")
SUFFIXES = {".py", ".md", ".txt", ".tsv", ".json", ".yml", ".yaml", ".sh", ".ps1", ".js", ".mjs", ".toml", ".example", ".cfg", ".ini"}

_OLD = "|".join(sorted((re.escape(old) for old in MOVES), key=len, reverse=True))
SLASHED = re.compile(rf"(?<![\w-])({TOP}/(?:tests/)?)({_OLD})(?![\w-])")
DOTTED = re.compile(rf"(?<![\w.-])({TOP}\.(?:tests\.)?)({_OLD.replace('/', '[.]')})(?![\w-])")
SPLIT = re.compile(rf"(?<=[\"']{TOP}[\"'], )([\"'])({_OLD})\1")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")


def moved(path: str) -> str:
    """The new path of a file or folder given from the repository root."""
    return SLASHED.sub(lambda m: m[1] + MOVES[m[2]], path, count=1) if path.startswith(f"{TOP}/") else path


def dotted(text: str) -> tuple[str, int]:
    return DOTTED.subn(lambda m: m[1] + MOVES[m[2].replace(".", "/")].replace("/", "."), text)


def relative_imports(path: str, text: str) -> tuple[str, int]:
    """Make a relative import absolute when the file and what it takes no longer stand to each other as before."""
    if "from ." not in text:
        return text, 0
    lines, count, package = text.splitlines(keepends=True), 0, path.split("/")[:-1]
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        base = package[:len(package) - node.level + 1]
        old = [*base, *(node.module or "").split(".")] if node.module else base
        after, target = moved(path).split("/")[:-1], moved("/".join(old)).split("/")
        kept = [*after[:len(after) - node.level + 1], *((node.module or "").split(".") if node.module else [])]
        if kept == target:
            continue
        line = lines[node.lineno - 1]
        new = re.sub(r"from\s+\.+[\w.]*", f"from {'.'.join(old)}", line, count=1)  # the old address: the dotted rule changes it
        assert new != line, f"{path}:{node.lineno}"
        lines[node.lineno - 1], count = new, count + 1
    return "".join(lines), count


def rewrite(path: str, text: str) -> tuple[str, Counter[str]]:
    counts: Counter[str] = Counter()
    if path.endswith(".py"):
        text, counts["relative import made absolute"] = relative_imports(path, text)
    out = []
    for line in text.splitlines(keepends=True):
        code = line.lstrip()
        new, n = dotted(line)
        if path.endswith("hook_registry/table.py"):
            kind = "place in the table"
        elif path.endswith(".py") and code.startswith(("from ", "import ")):
            kind = "import"
        else:
            kind = "dotted name in text"
        counts[kind] += n
        new, n = SLASHED.subn(lambda m: m[1] + MOVES[m[2]], new)
        counts["path in text"] += n
        new, n = SPLIT.subn(lambda m: ", ".join(m[1] + word + m[1] for word in MOVES[m[2]].split("/")), new)
        counts["name of a folder in a tuple"] += n
        out.append(new)
    return "".join(out), +counts


def main(apply: bool) -> None:
    tracked = [path for path in git("ls-files", "-z").split("\0") if path]
    new_only = [f"{TOP}/{folder}" for folder in ("component", "file") if (ROOT / TOP / folder).exists()]
    assert not new_only, f"moved already: {new_only}"
    total: Counter[str] = Counter()
    files: Counter[str] = Counter()
    texts: dict[str, bytes] = {}
    outside: list[str] = []
    for path in tracked:
        if path.startswith(SKIP) or Path(path).suffix not in SUFFIXES or not (ROOT / path).is_file():
            continue
        raw = (ROOT / path).read_bytes().decode("utf-8", "surrogateescape")
        text, counts = rewrite(path, raw)
        total += counts
        files.update(counts.keys())
        if text != raw:
            if path == f"{TOP}/tests/fixtures/direct_imports.txt":
                text = "".join(sorted(text.splitlines(keepends=True)))
            texts[moved(path)] = text.encode("utf-8", "surrogateescape")
            if moved(path) == path:
                outside.append(path)
    pairs = [(path, moved(path)) for path in tracked if moved(path) != path]
    print(f"{len(pairs)} files move; {len(texts)} files change")
    for kind, count in total.most_common():
        print(f"  {kind}: {count} in {files[kind]} files")
    print(f"{len(outside)} files that do not move change:", *outside, sep="\n  ")
    if not apply:
        return
    for old, new in pairs:
        (ROOT / new).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / old).replace(ROOT / new)
    for group, says in GROUPS.items():
        (ROOT / TOP / group / "__init__.py").write_bytes(f'"""{says}"""\n'.encode())
        if group != "file":  # no test folder is moved there
            (ROOT / TOP / "tests" / group / "__init__.py").write_bytes(b"")
    for path, data in texts.items():
        (ROOT / path).write_bytes(data)
    for folder in sorted({parent for old, _ in pairs for parent in (ROOT / old).parents if parent != ROOT / TOP and ROOT / TOP in parent.parents}, reverse=True):
        if folder.is_dir() and {child.name for child in folder.iterdir()} <= {"__pycache__"}:
            for child in (folder / "__pycache__").glob("*.pyc"):
                child.unlink()
            for left in (folder / "__pycache__", folder):
                if left.is_dir():
                    left.rmdir()
    git("add", "-A", "--", TOP, *{path for path in texts if not path.startswith(f"{TOP}/")})


if __name__ == "__main__":
    main("--apply" in sys.argv[1:])
