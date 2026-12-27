"""Checks before and after the move. Run at the root of the checkout to look at; it uses a data folder of its own.

    checks.py lists OUT.json            API routes, MCP tools and hooks, each in order
    checks.py same BEFORE.json AFTER.json   the two lists must agree; texts that name a file may differ and are counted
    checks.py alone [I N]               import every server module as the first one (part I of N)
    checks.py old                       search for imports of an old address
    checks.py left REPORT               search every text file for an old path that the report of the move does not name
    checks.py tests I N WEIGHTS.json OUT_DIR   run part I of N of the backend tests, shared out by their seconds
    checks.py fixtures                  write the two lists of the import graph test again (changes backend/tests/fixtures)
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path.cwd()
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]


def lists(out: str) -> int:
    from fastapi.routing import iter_route_contexts

    from backend.app import main
    from backend.app.main import app
    mh = next(m for name, m in sys.modules.items() if name.endswith(".hook_registry.module_hooks"))
    from backend.mcp import server

    assert ROOT in Path(main.__file__).parents, main.__file__
    tools = asyncio.run(server.mcp.list_tools())
    said = {
        "routes": [[sorted(r.methods or []), r.path or "/", r.name] for r in iter_route_contexts(app.routes)],
        "hooks": {k: [[h["id"], h["order"], h["payloadKeys"]] for h in v] for k, v in mh.registered().items()},
        "hook faults": mh.diagnostics(),
        "tools": [t.name for t in tools],
        "tool inputs": {t.name: t.inputSchema for t in tools},
        "tool texts": {t.name: t.description for t in tools},
    }
    Path(out).write_text(json.dumps(said, indent=1), encoding="utf-8")
    print(len(said["routes"]), "routes,", sum(map(len, said["hooks"].values())), "hooks,", len(tools), "tools,", len(said["hook faults"]), "hook faults")
    return 0


def same(before: str, after: str) -> int:
    a, b = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (before, after))
    bad = 0
    for key in a:
        if key == "tool texts":
            changed = [n for n in a[key] if a[key][n] != b[key].get(n)]
            print("tool texts that differ:", len(changed), changed)
            continue
        print("same" if a[key] == b[key] else "DIFFERENT", key)
        bad += a[key] != b[key]
    return bad


def alone(part: int = 1, of: int = 1) -> int:
    """Import each module with no other ``backend`` module loaded: finds circles that one order of loading hides."""
    names = sorted(p.removesuffix("/__init__.py").removesuffix(".py").replace("/", ".") for p in _python()
                   if not p.startswith(("backend/tests/", "backend/scripts/", "backend/physical_risk_worker/")) and not p.endswith("__main__.py"))
    bad = 0
    for name in names[part - 1::of]:
        for loaded in [m for m in sys.modules if m.split(".")[0] == "backend"]:
            del sys.modules[loaded]
        try:
            importlib.import_module(name)
        except BaseException as exc:  # noqa: BLE001 - reported
            bad += 1
            print("FAILS ALONE", name, f"{type(exc).__name__}: {str(exc)[:300]}")
    print(len(names[part - 1::of]), "modules,", bad, "fail")
    return bad


def left(report: str) -> int:
    """Old paths and module names, also behind a prefix no rule knows. Reads the table; run it before the commit of the move."""
    from plan import SRC, module_of, read_table
    here = set(subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout.splitlines())
    table = subprocess.run(["git", "show", "HEAD:docs/structure-map.tsv"], cwd=ROOT, capture_output=True, encoding="utf-8", check=True).stdout
    gone = {row.present for row in read_table(table)} - here
    old = gone | {(module_of(p) or p) for p in gone if p.endswith(".py")} | {p.removeprefix(SRC + "/") for p in gone if p.startswith(SRC + "/features/")}
    old |= {p.removeprefix(SRC + "/") for p in gone if p.startswith(SRC) and p.count("/") > SRC.count("/") + 2}
    said, bad = Path(report).read_text(encoding="utf-8"), 0
    for path in sorted(here):
        if path.startswith(("docs/structure-map", "docs/module-map", "docs/plugin.md", "scripts/structure_move/", "example_plugins/", "backend/pypsa/", "build/")):
            continue
        data = (ROOT / path).read_bytes()
        if b"\0" in data[:8000]:
            continue
        for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            for m in re.finditer(r"[\w./\\-]+", line):
                word = m[0].replace("\\", "/").strip("./")
                tails = [word, *(word[k.end():] for k in re.finditer("/", word))]
                if any(t in here or f"{SRC}/{t}" in here for t in tails) or not (hit := next((t for t in tails if t in old), None)):
                    continue
                if f"{path}:{number}:" not in said:
                    bad += 1
                    print("LEFT", f"{path}:{number}", hit)
    print(len(here), "files,", bad, "old paths that the report does not name")
    return bad


def tests(part: str, of: str, weights: str, out: str) -> int:
    """Run part I of N of the backend tests. The seconds of each file before the move share them out; the slowest files come first."""
    from plan import read_table
    new = {row.present: row.targets[0] for row in read_table((ROOT / "docs/structure-map.tsv").read_text(encoding="utf-8"))}
    known = {new.get(name, name): seconds for name, seconds in json.loads(Path(weights).read_text(encoding="utf-8")).items()}
    files = sorted((p for p in _python() if p.startswith("backend/tests/") and Path(p).name.startswith("test_")), key=lambda p: (-known.get(p, 5.0), p))
    bins: list[tuple[float, list[str]]] = [(0.0, []) for _ in range(int(of))]
    for name in files:
        at = min(range(len(bins)), key=lambda i: bins[i][0])
        bins[at] = (bins[at][0] + known.get(name, 5.0), [*bins[at][1], name])
    seconds, mine = bins[int(part) - 1]
    print(f"part {part} of {of}: {len(mine)} of {len(files)} files, about {seconds / 60:.0f} min on a free machine", flush=True)
    place = Path(out).resolve()
    place.mkdir(parents=True, exist_ok=True)
    return subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", f"--basetemp={place / f'tmp{part}'}",
                           "-o", "junit_family=xunit1", f"--junitxml={place / f'part{part}.xml'}", *sorted(mine)], cwd=ROOT, check=False,
                          env={**os.environ, "RAGNAROK_DATA_DIR": str(place / f"data{part}")}).returncode


def fixtures() -> int:
    """Write the two lists of the import graph test again: a unit is ``<part>/<function>`` after the move."""
    from backend.tests import _import_graph as graph
    edges, private = graph.read()
    for name, rows in (("import_cycles.txt", graph.cycle_edges(edges)), ("private_imports.txt", private)):
        place = ROOT / "backend/tests/fixtures" / name
        before = len(place.read_text(encoding="utf-8").splitlines())
        place.write_text("".join(f"{row}\n" for row in sorted(rows)), encoding="utf-8", newline="\n")
        print(f"{name}: {before} lines before, {len(rows)} now")
    print("units in one circle:", [len(group) for group in graph.cycles(edges)])
    return 0


def old() -> int:
    """Imports in the code that no file answers to, and imports of the published engine address inside the program."""
    from plan import PUBLISHED as forwards
    from plan import module_of
    files = _python()
    modules = {module_of(p) for p in files}
    bad = 0
    for path in files:
        package = (module_of(path) or "").split(".")
        package = package if path.endswith("/__init__.py") else package[:-1]
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8-sig"))):
            names = []
            if isinstance(node, ast.ImportFrom):
                names = [".".join([*package[:len(package) - node.level + 1], *filter(None, [node.module])]) if node.level else node.module or ""]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                if name.split(".")[0] != "backend":
                    continue
                if isinstance(node, ast.ImportFrom) and all(f"{name}.{a.name}" in modules for a in node.names):
                    continue  # the names are modules, and they are there
                published = name.startswith("backend.pypsa") and "backend.run.engine" in modules and not path.startswith("backend/pypsa/")
                if name not in modules or (published and name in forwards):
                    bad += 1
                    print("OLD", f"{path}:{node.lineno}", name)
    print(len(files), "files,", bad, "imports of an old address")
    return bad


def _python() -> list[str]:
    said = subprocess.run(["git", "ls-files", "backend/*.py", "scripts/*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in said.splitlines() if (ROOT / p).exists() and not p.startswith("scripts/structure_move/")]


if __name__ == "__main__":
    os.environ.setdefault("RAGNAROK_DATA_DIR", tempfile.mkdtemp(prefix="structure-move-"))
    what, *rest = sys.argv[1:]
    sys.exit(min(1, {"lists": lists, "same": same, "alone": lambda *a: alone(*map(int, a)), "old": old, "fixtures": fixtures, "left": left, "tests": tests}[what](*rest)))
