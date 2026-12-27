"""Rewrite the direct imports of some folders to names of the table, and shrink the list of the guard. How-to: ``docs/hook-tree.md``.

    python scripts/hook_tree/rewrite.py backend/market/market/fuel backend/app/main.py [--used app/units] [--dry-run]

``from backend.x.y import f as g`` becomes ``g = use("x.f")``: after the imports at the top of the file, elsewhere on the same line. A name that
the file uses as a type stays a direct import. It prints what it changed, what stays and what needs a person. A second run changes nothing.
"""
from __future__ import annotations

import argparse
import ast
import io
import itertools
import re
import sys
import tokenize
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.hook_registry.table import TABLE
from backend.paths import REPO_ROOT
from backend.tests import _hook_tree as tree
from backend.tests import _import_graph as graph

NAMES = {place: name for name, place in TABLE.items()}
IMPORT_USE = 'from backend.app.hook_registry.table import use'
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
#: ``backend/app/__init__.py`` runs before the table can be read.
BEFORE_THE_TABLE = {'backend/app/__init__.py'}


# ── what a place is ──────────────────────────────────────────────────────────


@cache
def _defined(module: tuple[str, ...]) -> dict[str, ast.AST | str]:
    """The top-level names of a module: the statement, or the place it is imported from."""
    file = REPO_ROOT.joinpath(*module).with_suffix('.py')
    file = file if file.is_file() else REPO_ROOT.joinpath(*module, '__init__.py')
    package = module if file.name == '__init__.py' else module[:-1]
    out: dict[str, ast.AST | str] = {}
    if not file.is_file():
        return out
    for node in ast.parse(file.read_text(encoding='utf-8')).body:
        if isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            out[node.name] = node
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else ()
            base += tuple(node.module.split('.')) if node.module else ()
            out |= {a.asname or a.name: f'{".".join(base)}:{a.name}' for a in node.names}
        elif isinstance(node, ast.Assign):
            call = next(iter(graph.table_calls([*ast.walk(ast.parse(IMPORT_USE)), node.value])), None)
            value = TABLE.get(call[1] or '') if call else None
            out |= {t.id: value or node.value for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            out[node.target.id] = node.value
    return out


def kind_of(place: str, depth: int = 0) -> str:
    """``module``, ``function``, ``class``, ``pydantic model``, ``type alias``, ``logger``, ``router`` or ``constant``."""
    module, _, name = place.partition(':')
    if not name:
        return 'module'
    found = _defined(tuple(module.split('.'))).get(name)
    if isinstance(found, str):
        return kind_of(found, depth + 1) if depth < 20 and found.startswith('backend.') and ':' in found else 'constant'
    if isinstance(found, FUNCTIONS):
        return 'function'
    if isinstance(found, ast.ClassDef):
        bases = [b.id for b in found.bases if isinstance(b, ast.Name)]
        known = [b for b in bases if b in _defined(tuple(module.split('.')))]
        model = 'BaseModel' in bases or (depth < 20 and any(kind_of(f'{module}:{b}', depth + 1) == 'pydantic model' for b in known))
        return 'pydantic model' if model else 'class'
    if isinstance(found, ast.Call):
        return {'getLogger': 'logger', 'APIRouter': 'router'}.get(getattr(found.func, 'attr', getattr(found.func, 'id', '')), 'constant')
    return 'type alias' if _is_type_text(found) else 'constant'


def _is_type_text(node: ast.AST | None) -> bool:
    """``dict[str, X]``, ``Callable[..]`` or ``A | B`` as the value of a name."""
    if isinstance(node, ast.BinOp):
        return isinstance(node.op, ast.BitOr) and all(isinstance(n, (ast.Name, ast.Subscript, ast.BinOp, ast.Attribute, ast.Constant)) for n in (node.left, node.right))
    return isinstance(node, ast.Subscript) and getattr(node.value, 'id', '') in {
        'dict', 'list', 'set', 'tuple', 'frozenset', 'type', 'Callable', 'Mapping', 'Sequence', 'Iterable', 'Iterator', 'Collection', 'Literal', 'Union', 'Optional', 'Annotated'}


# ── how a file uses its names ────────────────────────────────────────────────


def _names_in_type(node: ast.AST) -> set[str]:
    """The names a type expression needs; the values of ``Literal`` and of calls in it are none."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return _names_in_type(ast.parse(node.value, mode='eval').body)
        except SyntaxError:
            return set()
    if isinstance(node, ast.Call) or (isinstance(node, ast.Subscript) and ast.unparse(node.value).endswith('Literal')):
        return set()
    return set().union(*map(_names_in_type, ast.iter_child_nodes(node)))


def type_uses(file: ast.Module) -> dict[str, str]:
    """``{name: how}`` of the names a type checker must know as types: ``annotation``, ``base class`` or ``type alias``."""
    out: dict[str, str] = {}

    def add(how: str, *nodes: ast.AST | None) -> None:
        for node in filter(None, nodes):
            for name in _names_in_type(node):
                out.setdefault(name, how)

    for node in ast.walk(file):
        if isinstance(node, ast.arg | ast.AnnAssign):
            add('annotation', node.annotation)
        elif isinstance(node, FUNCTIONS):
            add('annotation', node.returns)
        elif isinstance(node, ast.ClassDef):
            add('base class', *node.bases)
        elif isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'cast' and node.args:
            add('annotation', node.args[0])
        elif isinstance(node, ast.Assign) and _is_type_text(node.value):
            add('type alias', node.value)
    return out


def _decorators(file: ast.Module) -> set[str]:
    return {n.id for d in ast.walk(file) for x in getattr(d, 'decorator_list', []) for n in ast.walk(x) if isinstance(n, ast.Name)}


# ── the new text of a file ───────────────────────────────────────────────────


class Counts(NamedTuple):
    script: Counter  # names by kind that become ``use("..")``
    stays: Counter  # names by reason that stay direct imports
    person: list[str]  # ``path:line: why``
    lines: Counter  # import lines: ``whole``, ``part``, ``stays``


def _comments(text: str) -> dict[int, str]:
    """``{line: comment}`` without the marks for a linter of imports, which mean nothing on an assignment."""
    found = {t.start[0]: t.string for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type == tokenize.COMMENT}
    rest = {line: re.sub(r'#\s*noqa(:\s*[A-Z]+\d+(\s*,\s*[A-Z]+\d+)*)?\s*([-—]\s*)?', '', c).strip() for line, c in found.items()}
    return {line: c if c.startswith('#') else f'# {c}' for line, c in rest.items() if c}


def _import_text(node: ast.ImportFrom, names: list[ast.alias], indent: str, comment: str) -> list[str]:
    head = f'{indent}from {"." * node.level}{node.module or ""} import '
    items = [a.name + (f' as {a.asname}' if a.asname else '') for a in names]
    line = head + ', '.join(items)
    if len(line) <= 150:
        return [line + comment]
    return [f'{head}({comment}', *(f'{indent}    {item},' for item in items), f'{indent})']


def new_text(path: str, text: str, wanted: list[tree.Use], counts: Counts) -> str:
    """The text of a file with the ``wanted`` uses taken by name."""
    file = ast.parse(text)
    types, decorators, comments = type_uses(file), _decorators(file), _comments(text)
    rows = text.split('\n')
    by_line: dict[int, dict[str, tree.Use]] = defaultdict(dict)
    for use in wanted:
        if use.how == 'text':
            counts.stays['a place written as text'] += 1
            counts.lines['stays'] += 1
        else:
            by_line[use.line][use.alias] = use
    bound = {n.id for n in ast.walk(file) if isinstance(n, ast.Name)} | {n.arg for n in ast.walk(file) if isinstance(n, ast.arg)}
    bound |= {n.name for n in ast.walk(file) if isinstance(n, (*FUNCTIONS, ast.ClassDef))}
    known = next((a.asname or a.name for n in file.body if isinstance(n, ast.ImportFrom) and (n.module or '').endswith('hook_registry.table')
                  for a in n.names if a.name == 'use'), None)
    call = known or ('use' if 'use' not in bound else 'from_table')
    edits: dict[int, tuple[int, list[str]]] = {}
    for node in ast.walk(file):
        if not isinstance(node, (ast.Import, ast.ImportFrom)) or node.lineno not in by_line:
            continue
        found = by_line[node.lineno]
        fits = []
        for a in node.names:
            use = found.get(a.asname or a.name)
            if use is None:
                continue
            reason = ('runs before the table' if path in BEFORE_THE_TABLE else 'only for type checking' if use.type_only else types.get(use.alias))
            if reason:
                counts.stays[f'{kind_of(use.place)}, {reason}'] += 1
            else:
                fits.append((a, use))
        if not fits:
            counts.lines['stays'] += 1
            continue
        rest = [a for a in node.names if a not in [f for f, _ in fits]]
        first, last = node.lineno, node.end_lineno or node.lineno
        own = {line: c for line, c in comments.items() if first <= line <= last}
        before, after = rows[first - 1][:node.col_offset], rows[last - 1].encode()[node.end_col_offset:].decode().strip()
        why = ''
        if before.strip() or (after and not after.startswith('#')):
            why = 'shares its line with another statement'
        elif isinstance(node, ast.Import) and (rest or any(not a.asname for a, _ in fits)):
            why = 'import a.b without a name of its own'
        elif first != last and any(line not in {first, *(a.lineno for a in node.names)} for line in own):
            why = 'a comment inside the import'
        elif missing := [use.place for _, use in fits if use.place not in NAMES]:
            why = f'not in the table, run generate.py first: {missing}'
        if why:
            counts.person.append(f'{path}:{first}: {why}')
            continue
        lines = []
        if rest:
            assert isinstance(node, ast.ImportFrom)
            head = rows[first - 1].rpartition('#')[2] if first != last and first in own else ''  # a comment behind the bracket
            mark = f'  {after}' if first == last and after else f'  #{head}' if head else ''
            own.pop(first, None)
            lines = _import_text(node, rest, before, mark)
            own = {} if first == last else own
            if own.keys() & {a.lineno for a in rest}:
                counts.person.append(f'{path}:{first}: a comment on a name that stays')
                continue
        if first != last and first in own and all(a.lineno != first for a, _ in fits):
            lines.append(before + own.pop(first))
        for a, use in fits:
            comment = own.pop(a.lineno, '')
            lines.append(f'{before}{use.alias} = {call}("{NAMES[use.place]}")' + (f'  {comment}' if comment else ''))
            counts.script[kind_of(use.place) + (', in a decorator' if use.alias in decorators else '')] += 1
        counts.lines['part' if rest and any((a.asname or a.name) in found for a in rest) else 'whole'] += 1
        edits[first] = (last, lines)
    if not edits:
        return gather(text)
    if known is None:
        edits_at = _place_of_use(file, set(edits))
        line = IMPORT_USE + ('' if call == 'use' else f' as {call}')
        last, lines = edits.get(edits_at, (edits_at - 1, []))
        edits[edits_at] = (last, [line, *lines])
    for first, (last, lines) in sorted(edits.items(), reverse=True):
        rows[first - 1:last] = lines
    return gather('\n'.join(rows))


def gather(text: str) -> str:
    """Put the ``x = use("..")`` lines between the imports at the top of a file after the last of these imports."""
    file = ast.parse(text)
    calls = {a.asname or a.name for n in file.body if isinstance(n, ast.ImportFrom) and (n.module or '').endswith('hook_registry.table') for a in n.names}

    def by_name(node: ast.stmt) -> bool:
        return (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and getattr(node.value.func, 'id', None) in calls
                and isinstance(node.targets[0], ast.Name))

    top = file.body[1:] if file.body and isinstance(file.body[0], ast.Expr) else file.body
    run = list(itertools.takewhile(lambda n: isinstance(n, (ast.Import, ast.ImportFrom)) or by_name(n), top))
    while run and by_name(run[-1]):
        run.pop()
    moved = [n for n in run if by_name(n)]
    if not moved:
        return text
    rows = text.split('\n')
    start, end = run[0].lineno, run[-1].end_lineno or run[-1].lineno
    chunks, gone = [], set()
    for node in moved:
        first = node.lineno
        while first > start and rows[first - 2].startswith('#'):  # its comment goes with it
            first -= 1
        lines = range(first, (node.end_lineno or node.lineno) + 1)
        chunks += [rows[n - 1] for n in lines]
        gone |= set(lines)
    kept = [rows[n - 1] for n in range(start, end + 1) if n not in gone]
    kept = [row for n, row in enumerate(kept) if row.strip() or (n and kept[n - 1].strip())]
    after = rows[end:]
    if any(by_name(n) for n in top[len(run):len(run) + 1]):  # one block with the lines that stand there already
        after = after[next(i for i, row in enumerate(after) if row.strip()):]
    out = '\n'.join([*rows[:start - 1], *kept, '', *chunks, *after])
    ast.parse(out)
    return out


def _place_of_use(file: ast.Module, changed: set[int]) -> int:
    """The line before which ``use`` is imported: the first import of Ragnarok's own code, or the first statement that needs it."""
    imports = [n for n in file.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    own = [n.lineno for n in imports if (n.level or (n.module or '').split('.')[0] == 'backend' if isinstance(n, ast.ImportFrom) else n.names[0].name.startswith('backend'))]
    needs = [n.lineno for n in file.body if not isinstance(n, (*FUNCTIONS, ast.ClassDef)) and any(n.lineno <= c <= (n.end_lineno or 0) for c in changed)]
    if own or needs:
        return min(own + needs)
    if imports:
        return (imports[-1].end_lineno or 0) + 1
    doc = file.body[0]
    return (doc.end_lineno or 0) + 1 if isinstance(doc, ast.Expr) else doc.lineno


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('callers', nargs='+', help='folders or files whose imports are rewritten')
    parser.add_argument('--used', action='append', help='only what is taken from this unit, e.g. app/units (may be repeated)')
    parser.add_argument('--dry-run', action='store_true', help='print the counts and write nothing')
    args = parser.parse_args()
    callers = [(REPO_ROOT / c).resolve().relative_to(REPO_ROOT).as_posix() for c in args.callers]
    if gone := [c for c in callers if not (REPO_ROOT / c).exists()]:
        parser.error(f'no such file or folder: {gone}')
    by_file: dict[str, list[tree.Use]] = defaultdict(list)
    for use in tree.present():  # a file may import one thing in several functions, which is one line of the list
        if use.how != 'table' and any(use.path == c or use.path.startswith(f'{c}/') for c in callers) and (not args.used or use.used in args.used):
            by_file[use.path].append(use)
    counts = Counts(Counter(), Counter(), [], Counter())
    changed = {}
    for file in graph.module_files().values():
        path = file.relative_to(REPO_ROOT).as_posix()
        if not args.used and any(path == c or path.startswith(f'{c}/') for c in callers):
            by_file.setdefault(path, [])
    for path, wanted in sorted(by_file.items()):
        text = (REPO_ROOT / path).read_text(encoding='utf-8')
        if (new := new_text(path, text, wanted, counts)) != text:
            changed[path] = new
    print(f'files: {len(changed)} of {len(by_file)} change')
    print(f'import lines: {counts.lines["whole"]} go whole, {counts.lines["part"]} go in part, {counts.lines["stays"]} stay, {len(counts.person)} need a person')
    for title, rows in (('names by script', counts.script), ('names that do not fit', counts.stays)):
        print(f'{title}: {sum(rows.values())}')
        for kind, count in rows.most_common():
            print(f'  {count:5}  {kind}')
    for line in counts.person:
        print(f'needs a person: {line}')
    if args.dry_run or not changed:
        return
    for path, new in changed.items():
        (REPO_ROOT / path).write_text(new, encoding='utf-8', newline='\n')
    graph.repository.cache_clear()
    tree.present.cache_clear()
    print('list: {} -> {}'.format(*tree.shrink()))


if __name__ == '__main__':
    main()
