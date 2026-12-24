"""The bulk move of docs/structure-map.md, checklist item 4. See README.md beside this file.

    python scripts/structure_move/move.py docs/structure-map.tsv [--dry-run] [--whole-split | --leave-split] [--report FILE]

Everything is worked out in memory first; the first file is touched only when nothing speaks against the move.
"""
from __future__ import annotations

import argparse
import ast
import posixpath
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan import Plan, Refused, make, read_table, whole  # noqa: E402
from rewrite import Result, rewrite  # noqa: E402

RESET = "git add -A; git reset --hard HEAD"
FORWARD = '''"""Forwards to :mod:`{new}`: plugins import this address (docs/plugin.md). Code of the program imports the new one."""
from __future__ import annotations

from typing import Any

import {new} as _new

__all__ = [name for name in dir(_new) if not name.startswith("_")]


def __getattr__(name: str) -> Any:
    return getattr(_new, name)
'''


def forwarding_files(plan: Plan) -> dict[str, str]:
    """The published addresses of the engine. Each looks a name up in the module of the new place, so nothing is loaded twice."""
    if plan.modules.get("backend.pypsa") in (None, "backend.pypsa"):
        return {}
    out = {}
    for old, path in (("backend.pypsa", "__init__.py"), ("backend.pypsa.network", "network/__init__.py"), ("backend.pypsa.network.serialize", "network/serialize.py"),
                      ("backend.pypsa.results", "results/__init__.py")):
        if plan.modules.get(old):
            out[f"backend/pypsa/{path}"] = FORWARD.format(new=plan.modules[old])
    return out


def git(root: Path, *args: str, text: str | None = None) -> str:
    done = subprocess.run(["git", "-c", "core.quotepath=false", "-c", "core.safecrlf=false", *args], cwd=root, input=text, capture_output=True,
                          text=True, encoding="utf-8")
    if done.returncode:
        raise RuntimeError(f"git {' '.join(args)[:200]}: {done.stderr.strip()}")
    return done.stdout


def read_all(root: Path, tracked: list[str]) -> tuple[dict[str, str], set[str]]:
    """Text of every tracked text file with ``\\n`` ends, and which of them have ``\\r\\n`` on disk."""
    texts, windows = {}, set()
    for path in tracked:
        data = (root / path).read_bytes()
        if b"\0" in data[:8000]:
            continue
        try:
            said = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if "\r\n" in said:
            windows.add(path)
            said = said.replace("\r\n", "\n")
        texts[path] = said
    return texts, windows


def prepare(root: Path, table: Path, leave_split: bool = False, whole_split: bool = False) -> tuple[Plan, dict[str, str], Result, set[str]]:
    """The plan, the new text of every file that changes (by OLD path), and the report. Writes nothing."""
    if dirty := git(root, "status", "--porcelain"):
        raise Refused(["the tree is not clean:", *dirty.splitlines()[:20]])
    tracked = git(root, "ls-files", "-z").rstrip("\0").split("\0")
    texts, windows = read_all(root, tracked)
    rows = read_table(table.read_text(encoding="utf-8"))
    plan = make(whole(rows) if whole_split else rows, tracked, {p: t for p, t in texts.items() if p.endswith(".py")}, leave_split)
    result, changed = Result(), {}
    for path, source in texts.items():
        if path in plan.merged:
            continue
        new = rewrite(plan, path, source, result)
        if new != source:
            changed[path] = new
    wrong = []
    for path, source in changed.items():
        if path.endswith(".py"):
            try:
                ast.parse(source)
            except SyntaxError as exc:
                wrong.append(f"a rule broke the syntax of {path}, line {exc.lineno}: mend rewrite.py")
    if wrong:
        raise Refused(wrong)
    return plan, changed, result, windows


def _init_text(plan: Plan, path: str) -> str:
    """Empty, but beside a split file that stays: there the package it belonged to must still be loaded before it, as Python did in the old folder."""
    if path not in plan.first:
        return ""
    return f'"""A file that is still to be cut stays here. The package it belonged to is loaded before it, as in the old folder."""\nimport {plan.first[path]}  # noqa: F401\n'


def apply(root: Path, plan: Plan, changed: dict[str, str], windows: set[str]) -> list[str]:
    """Move, write, tidy up. Returns the old folders that could not be removed.

    The files are renamed and staged by one ``git add -A``. ``git mv`` stages exactly the same (Git stores no renames, it finds them by content),
    but takes a minute more for this many files.
    """
    for old in plan.merged:
        (root / old).unlink()
    todo = plan.moves
    taken = {p.lower() for p in todo}
    aside = {old: f"{old}.moving" for old, new in todo.items() if new.lower() in taken}
    for old, spare in aside.items():  # its target is the present place of another file
        (root / old).rename(root / spare)
    for old, new in todo.items():
        (root / new).parent.mkdir(parents=True, exist_ok=True)
        if (root / new).exists():
            raise FileExistsError(f"{new} is there already and is not tracked")
        (root / aside.get(old, old)).rename(root / new)
    extra = {p: _init_text(plan, p) for p in plan.init_files} | forwarding_files(plan)
    for path, source in [*((plan.files[old], new) for old, new in changed.items()), *extra.items()]:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(source.encode("utf-8"))
    for old in changed:
        if old in windows:
            place = root / plan.files[old]
            place.write_bytes(place.read_bytes().replace(b"\n", b"\r\n"))
    git(root, "add", "-A")
    return _tidy(root, plan)


def _tidy(root: Path, plan: Plan) -> list[str]:
    """Remove the folders the move left empty, with the ``__pycache__`` in them. Anything else in them stays and is reported."""
    kept = {posixpath.dirname(p) for p in git(root, "ls-files", "-z").split("\0")}
    folders = sorted({posixpath.dirname(p) for p in [*plan.moves, *plan.merged]}, key=len, reverse=True)
    left = []
    while folders:
        folder = folders.pop(0)
        place = root / folder
        if folder in kept or not folder or not place.is_dir():
            continue
        shutil.rmtree(place / "__pycache__", ignore_errors=True)
        rest = [p.name for p in place.iterdir()]
        if not rest:
            place.rmdir()
            folders.append(posixpath.dirname(folder))
        elif not any(k.startswith(folder + "/") for k in kept) and all((place / r).is_file() for r in rest):
            left.append(f"{folder}: {', '.join(rest)}")
    return left


def report(plan: Plan, changed: dict[str, str], result: Result, seconds: float) -> str:
    roots = Counter("/".join(old.split("/")[:3 if old.startswith("frontend") else 2]) for old in plan.moves)
    out = [f"files moved: {len(plan.moves)} ({', '.join(f'{k} {v}' for k, v in roots.items())})",
           f"files joined to another (docstring only): {len(plan.merged)}",
           f"split files left in place: {len(plan.left)}", *(f"  {p}" for p in plan.left),
           f"__init__.py files written: {len(plan.init_files)}", f"forwarding files: {len(forwarding_files(plan))}",
           f"files with new text: {len(changed)}", "references rewritten:"]
    out += [f"  {v:6d}  {k}" for k, v in result.counts.most_common()]
    code = [x for x in result.left if x.code]
    prose = [x for x in result.left if not x.code]
    for title, rows in (("not resolved, in code or settings", code), ("not resolved, in comments and documents", prose)):
        out.append(f"{title}: {len(rows)}")
        out += [f"  {x.path}:{x.line}: {x.text}  ({x.why})" for x in sorted(rows, key=lambda x: (x.path, x.line))]
    return "\n".join([*out, f"{seconds:.1f} s"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("table", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the report, change nothing")
    split = ap.add_mutually_exclusive_group()
    split.add_argument("--whole-split", action="store_true", help="split files move whole to their first target, to be cut there")
    split.add_argument("--leave-split", action="store_true", help="split files stay where they are; imports from and to them are rewritten")
    ap.add_argument("--report", type=Path, help="write the report there too (a place outside the repository)")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root, start = Path.cwd(), time.time()
    if not (root / ".git").exists():
        print("run this from the root of the repository", file=sys.stderr)
        return 2
    try:
        plan, changed, result, windows = prepare(root, args.table, args.leave_split, args.whole_split)
    except Refused as no:
        print("REFUSED, nothing was changed:", *no.args[0], sep="\n  ", file=sys.stderr)
        return 2
    if args.dry_run:
        print("\n".join(f"{a} -> {b}" for a, b in plan.moves.items()))
        print("\n".join(f"new: {p}" for p in [*plan.init_files, *forwarding_files(plan)]))
    else:
        try:
            print(f"worked out in {time.time() - start:.0f} s, moving ...", flush=True)
            left = apply(root, plan, changed, windows)
        except BaseException:
            print(f"\nSTOPPED HALF WAY. Go back to the state before with:  {RESET}\nThen start again.", file=sys.stderr)
            raise
        if left:
            print("old folders with files that are not tracked, look at them:", *left, sep="\n  ")
    said = report(plan, changed, result, time.time() - start)
    print(said)
    if args.report:
        args.report.write_text(said, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
