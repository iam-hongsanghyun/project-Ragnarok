"""The import graph between backend units, read from the source text (nothing is imported or run).

A unit is ``backend/app/<area>/<module>`` or ``backend/pypsa/<part>``; a file standing directly in one of those folders is a unit
of its own. Imports inside functions count; imports for type checking only do not, since they never run.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _parts(path: Path, root: Path) -> tuple[str, ...]:
    parts = path.relative_to(root).with_suffix('').parts
    return parts[:-1] if parts[-1] == '__init__' else parts


def unit_of(module: tuple[str, ...]) -> str:
    """``('backend', 'app', 'run', 'chain', 'stages')`` -> ``run/chain``; ``('backend', 'pypsa', 'rolling')`` -> ``pypsa/rolling``."""
    if module[1] == 'pypsa':
        return '/'.join(module[1:3])
    return '/'.join(module[2:4]) or 'app'


def _runtime_nodes(tree: ast.AST):
    """Every node except the body of ``if TYPE_CHECKING:``."""
    todo = [tree]
    while todo:
        node = todo.pop()
        yield node
        if isinstance(node, ast.If) and 'TYPE_CHECKING' in ast.unparse(node.test):
            todo.extend(node.orelse)
        else:
            todo.extend(ast.iter_child_nodes(node))


def read(root: Path = ROOT) -> tuple[dict[tuple[str, str], set[str]], set[str]]:
    """Read the imports: ``{(importing unit, imported unit): places}`` and the private names one unit takes from another."""
    files = {_parts(p, root): p for top in ('app', 'pypsa') for p in (root / 'backend' / top).rglob('*.py')}
    edges: dict[tuple[str, str], set[str]] = defaultdict(set)
    private: set[str] = set()
    for module, path in files.items():
        package = module if path.name == '__init__.py' else module[:-1]
        source, aliases = unit_of(module), {}
        nodes = list(_runtime_nodes(ast.parse(path.read_text(encoding='utf-8'))))

        def note(target: tuple[str, ...], line: int) -> bool:
            if target[:2] not in {('backend', 'app'), ('backend', 'pypsa')} or unit_of(target) == source:
                return False
            edges[(source, unit_of(target))].add(f'{"/".join(module)}:{line}')
            return True

        for node in nodes:
            if isinstance(node, ast.Import):
                for name in node.names:
                    note(tuple(name.name.split('.')), node.lineno)
            elif isinstance(node, ast.ImportFrom):
                base = package[:len(package) - node.level + 1] if node.level else ()
                base += tuple(node.module.split('.')) if node.module else ()
                for name in node.names:
                    full = (*base, name.name)
                    target = full if full in files else base
                    if note(target, node.lineno):
                        if target == full:
                            aliases[name.asname or name.name] = target
                        if name.name.startswith('_') and not name.name.startswith('__'):
                            private.add(f'{source} <- {".".join(target[1:])}{"" if target == full else "." + name.name}')
        for node in nodes:
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases
                    and node.attr.startswith('_') and not node.attr.startswith('__')):
                private.add(f'{source} <- {".".join(aliases[node.value.id][1:])}.{node.attr}')
    return dict(edges), private


def cycles(edges) -> list[set[str]]:
    """Groups of units that all reach each other (strongly connected components of more than one unit), largest first."""
    out: dict[str, set[str]] = defaultdict(set)
    for source, target in edges:
        out[source].add(target)

    def reach(start: str) -> set[str]:
        seen, todo = set(), [start]
        while todo:
            for nxt in out.get(todo.pop(), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    reached = {unit: reach(unit) for unit in list(out)}
    groups = {frozenset(b for b in reached[a] if a in reached.get(b, ())) for a in reached if a in reached[a]}
    return sorted((set(g) for g in groups), key=lambda g: (-len(g), sorted(g)))


#: ``shed_carrier`` reads the carrier of load shedding from the app settings. This one import alone holds ``pypsa/utils``, the place of shared
#: helpers, in the large cycle. It is set aside, or every new use of a helper would count as a new import on a cycle.
SET_ASIDE = ('pypsa/utils', 'core/settings')


def cycle_edges(edges) -> set[str]:
    """The imports that lie on a cycle without :data:`SET_ASIDE`: both units are in the same group."""
    edges = {e for e in edges if e != SET_ASIDE}
    groups = cycles(edges)
    return {f'{a} -> {b}' for a, b in edges if any(a in g and b in g for g in groups)}
