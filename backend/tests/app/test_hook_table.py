"""The one table of the backend (``backend/app/hook_registry/table.py``) and what still goes past it. The how-to: ``docs/hook-tree.md``.

``fixtures/direct_imports.txt`` holds every direct import from one unit of Ragnarok to another and only shrinks: a new case is refused, and a
case that is gone must be deleted (``python -m backend.tests._hook_tree shrink``). Never add a line.
"""
from __future__ import annotations

import ast
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from backend.app.hook_registry.table import TABLE, use
from backend.paths import REPO_ROOT
from backend.tests import _hook_tree as tree
from backend.tests import _import_graph as graph

TABLE_FILE = REPO_ROOT / 'backend' / 'app' / 'hook_registry' / 'table.py'
#: Files that load a module by a name worked out while running, so the list cannot show what they load.
LOADS_BY_VARIABLE = {
    'backend/app/hook_registry/module_hooks.py': 'finds every hooks.py by scan',
    'backend/app/hook_registry/table.py': 'the table itself',
    'backend/market/structure/stages/market_clock/parts.py': 'the connections of a market run; an environment variable can name a function outside this repository',
}


# ── the table ────────────────────────────────────────────────────────────────


def _lines() -> list[str]:
    """The names as they stand in the file: a dictionary forgets a name written twice."""
    body = ast.parse(TABLE_FILE.read_text(encoding='utf-8')).body
    table = next(n.value for n in body if isinstance(n, ast.AnnAssign) and getattr(n.target, 'id', '') == 'TABLE')
    return [key.value for key in table.keys]


def test_the_table_has_one_line_for_each_name_sorted():
    names = _lines()
    twice = sorted(name for name, count in Counter(names).items() if count > 1)
    assert not twice, f'written twice: {twice}'
    assert names == sorted(names), 'sort the lines of TABLE'
    text = TABLE_FILE.read_text(encoding='utf-8').splitlines()
    assert all(f'    "{name}": "{place}",' in text for name, place in TABLE.items()), 'one line for each name'


def _wrong_lines(table: dict[str, str], files) -> list[str]:
    wrong, names = [], defaultdict(set)
    for name, place in table.items():
        unit, _, what = name.partition('.')
        module = tuple(place.partition(':')[0].split('.'))
        if not unit.isidentifier() or not what.isidentifier():
            wrong.append(f'{name}: a name is <unit>.<what>')
        if module not in files and module not in graph.ROOT_FILES:
            wrong.append(f'{name}: {place} is in no module of a unit')
        names[place].add(name)
    return wrong + [f'{place}: has several names, {sorted(found)}' for place, found in names.items() if len(found) > 1]


def test_every_place_is_in_a_unit_and_has_one_name():
    assert not (wrong := _wrong_lines(TABLE, graph.module_files())), '\n'.join(wrong)


def test_every_name_gives_a_real_object():
    wrong = []
    for name in TABLE:
        try:
            use(name)
        except Exception as exc:  # noqa: BLE001 - every bad line is shown at once
            wrong.append(f'{name}: {type(exc).__name__}: {exc}')
    assert not wrong, '\n'.join(wrong)


@pytest.mark.parametrize(('table', 'said'), [
    ({'fuel': 'backend.market.market.fuel.routes'}, '<unit>.<what>'),
    ({'fuel.x': 'backend.market.market.nothing:x'}, 'no module'),
    ({'fuel.x': 'pandas:x'}, 'no module'),
    ({'fuel.x': 'backend.mcp.server:x'}, 'no module'),
    ({'fuel.a': 'backend.market.market.fuel.edit', 'fuel.b': 'backend.market.market.fuel.edit'}, 'several names'),
])
def test_a_wrong_line_is_refused(table, said):
    assert said in '\n'.join(_wrong_lines(table, graph.module_files()))


def test_an_unknown_name_says_where_the_table_is():
    with pytest.raises(KeyError, match=r'hook_registry/table.py'):
        use('no.such_name')


def test_the_table_reads_the_place_at_every_call(monkeypatch):
    from backend.market.structure.horizon.stochastic import scenarios
    monkeypatch.setattr(scenarios, 'apply_scenarios', 'replaced')
    assert use('stochastic.apply_scenarios') == 'replaced'


def test_a_missing_object_is_an_import_error(monkeypatch):
    monkeypatch.setitem(TABLE, 'fuel.nothing', 'backend.market.market.fuel.edit:nothing')
    with pytest.raises(ImportError, match='nothing'):
        use('fuel.nothing')


def test_the_table_imports_the_standard_library_only():
    nodes = ast.walk(ast.parse(TABLE_FILE.read_text(encoding='utf-8')))
    names = [m for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for m in ([a.name for a in n.names] if isinstance(n, ast.Import) else ['.' * n.level + (n.module or '')])]
    assert names and not [m for m in names if m.split('.')[0] not in sys.stdlib_module_names]
    loads = "import sys, backend.app.hook_registry.table; print([m for m in sys.modules if m.startswith('backend.')])"
    out = subprocess.run([sys.executable, '-X', 'utf8', '-c', loads], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
    assert set(ast.literal_eval(out)) == {'backend.app', 'backend.app._pandas_compat', 'backend.app.hook_registry', 'backend.app.hook_registry.table', 'backend.env_file'}


# ── who uses it, and who goes past it ────────────────────────────────────────


def test_no_new_import_goes_past_the_table():
    now, old = tree.direct(tree.present()), tree.listed()
    new = [f'{case}  (line {now[case].line})' for case in sorted(now.keys() - old)]
    assert not new, ('take it by its name in backend/app/hook_registry/table.py: run scripts/hook_tree/generate.py, then scripts/hook_tree/rewrite.py '
                     'with this file (docs/hook-tree.md):\n' + '\n'.join(new))
    gone = sorted(old - now.keys())
    assert not gone, 'gone, run `python -m backend.tests._hook_tree shrink`:\n' + '\n'.join(gone)
    lines = tree.LIST.read_text(encoding='utf-8').splitlines()
    assert lines == sorted(set(lines)), 'the list is sorted by the file that imports'


def test_every_name_asked_for_is_in_the_table_and_every_line_is_needed():
    asked = defaultdict(set)
    for path in graph.module_files().values():
        for line, name in graph.table_calls(list(ast.walk(ast.parse(path.read_text(encoding='utf-8'))))):
            asked[name].add(f'{path.relative_to(REPO_ROOT).as_posix()}:{line}')
    assert None not in asked, f'write the name out, use("<unit>.<what>"), or nobody finds the use: {asked[None]}'
    assert not (unknown := {name: places for name, places in asked.items() if name not in TABLE}), f'not in the table: {unknown}'
    still_direct = {case.partition(': ')[2] for case in tree.listed()}
    idle = sorted(name for name, place in TABLE.items() if name not in asked and place not in still_direct)
    assert not idle, f'nobody needs these lines of the table, run scripts/hook_tree/generate.py: {idle}'


def test_a_unit_imports_its_own_files_plainly():
    wrong = [f'{i.path}:{i.line}: {i.place}' for i in graph.repository()[0] if i.how == 'table' and tree.unit_of(i.source) == tree.unit_of(i.target)]
    assert not wrong, 'the table is for what belongs to another unit; import these:\n' + '\n'.join(wrong)


def test_no_file_hides_what_it_loads():
    unread = graph.repository()[1]
    assert not (new := unread - LOADS_BY_VARIABLE.keys()), f'importlib with a name the list cannot read; use the table: {sorted(new)}'
    assert not (gone := LOADS_BY_VARIABLE.keys() - unread), f'delete from LOADS_BY_VARIABLE: {sorted(gone)}'


def _write(root, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding='utf-8')


def test_the_reader_sees_every_way_past_the_table(tmp_path):
    _write(tmp_path, {
        'backend/app/main.py': 'from backend.market.market.fuel import routes\nfrom .session import store\n',
        'backend/app/session/store.py': 'from backend.paths import REPO_ROOT\nfrom ...env_file import load_env_file\nfrom backend import paths\n',
        'backend/run/engine/solve.py': 'import backend.market.market.fuel.plan\n',
        'backend/market/market/fuel/__init__.py': '',
        'backend/market/market/fuel/plan.py': 'from . import routes\nimport pandas\n',
        'backend/market/market/fuel/routes.py': 'import importlib\ndef f(name):\n    return importlib.import_module(name)\n',
        'backend/market/market/rules/a.py': (
            'from typing import TYPE_CHECKING\nfrom importlib import import_module\nfrom backend.app.hook_registry.table import use\n'
            'if TYPE_CHECKING:\n    from backend.market.market.fuel.plan import Plan\n'
            'def f():\n    from ..fuel import plan\n    import_module("backend.market.market.fuel.routes")\n    import_module("..fuel.plan", __package__)\n'
            '    __import__("backend.settings.keys")\n    return use("fuel.plan")\n'
            'PLACES = {"run": "backend.market.market.fuel.plan:run", "part": "backend.app"}\n'),
        'backend/settings/keys.py': 'import_module(f"{__package__}.{x}")\nimport_module(f"other.{x}")\n',
        'backend/settings/more.py': 'from . import keys\nimport_module(f"backend.{x}")\n',
    })
    read, unread = graph.imports(tmp_path, table={'fuel.plan': 'backend.market.market.fuel.plan'})
    assert {(u.path.removeprefix('backend/'), u.line, u.place.removeprefix('backend.'), u.how) for u in tree.uses(read)} == {
        ('app/main.py', 1, 'market.market.fuel.routes', 'import'),
        ('app/main.py', 2, 'app.session.store', 'import'),
        ('app/session/store.py', 1, 'paths:REPO_ROOT', 'import'),
        ('app/session/store.py', 2, 'env_file:load_env_file', 'import'),
        ('app/session/store.py', 3, 'paths', 'import'),
        ('run/engine/solve.py', 1, 'market.market.fuel.plan', 'import'),
        ('market/market/rules/a.py', 5, 'market.market.fuel.plan:Plan', 'import'),
        ('market/market/rules/a.py', 7, 'market.market.fuel.plan', 'import'),
        ('market/market/rules/a.py', 8, 'market.market.fuel.routes', 'importlib'),
        ('market/market/rules/a.py', 9, 'market.market.fuel.plan', 'importlib'),
        ('market/market/rules/a.py', 10, 'settings.keys', 'importlib'),
        ('market/market/rules/a.py', 11, 'market.market.fuel.plan', 'table'),
        ('market/market/rules/a.py', 12, 'market.market.fuel.plan:run', 'text'),
        ('settings/more.py', 1, 'settings.keys', 'import'),
    }
    assert unread == {'backend/market/market/fuel/routes.py', 'backend/settings/more.py'}


def test_a_name_of_the_table_counts_in_the_import_graph_as_its_import_did(tmp_path, monkeypatch):
    monkeypatch.setitem(graph.TABLE, 'fuel.plan', 'backend.market.market.fuel.plan')
    _write(tmp_path, {
        'backend/market/market/fuel/plan.py': '',
        'backend/market/market/rules/a.py': 'from backend.app.hook_registry.table import use\nplan = use("fuel.plan")\nplan._own()\n',
    })
    edges, private = graph.read(tmp_path)
    assert set(edges) == {('market/rules', 'market/fuel')}
    assert private == {'market/rules <- market.fuel.plan._own'}


def test_names_follow_the_scheme():
    places = {
        'backend.market.structure.horizon.stochastic.scenarios:apply_scenarios': 'stochastic.apply_scenarios',
        'backend.component.generation.outages.routes': 'outages_generation.routes',
        'backend.app.outages:PartialOutages': 'outages_app.PartialOutages',
        'backend.app.outages.outage_rates:PartialOutages': 'outages_app.outage_rates_PartialOutages',
        'backend.market.market.contracts.tariff_rules:RULES': 'contracts_market.tariff_rules_RULES',
        'backend.market.market.contracts.refund_rules:RULES': 'contracts_market.refund_rules_RULES',
        'backend.market.market.fuel': 'fuel.package',
        'backend.paths:REPO_ROOT': 'paths.REPO_ROOT',
    }
    assert tree.names_for(places, {}) == places
    assert tree.names_for(['backend.market.market.fuel.edit'], {'prices.edit': 'backend.market.market.fuel.edit'}) == {'backend.market.market.fuel.edit': 'prices.edit'}


# ── the script that rewrites ─────────────────────────────────────────────────


@pytest.fixture(scope='module')
def rewriter():
    sys.path.insert(0, str(REPO_ROOT / 'scripts' / 'hook_tree'))
    try:
        import rewrite
    finally:
        sys.path.pop(0)
    return rewrite


def _rewritten(rewriter, text: str) -> tuple[str, list[str]]:
    path = 'backend/market/market/rules/a.py'
    with TemporaryDirectory() as folder:
        _write(Path(folder), {path: text, 'backend/market/market/fuel/edit.py': '', 'backend/market/market/fuel/__init__.py': '', 'backend/app/exchange/__init__.py': ''})
        found = graph.imports(Path(folder))[0]
    counts = rewriter.Counts(Counter(), Counter(), [], Counter())
    return rewriter.new_text(path, text, [u for u in tree.uses(found) if u.how != 'table'], counts), counts.person


def test_the_rewritten_form(rewriter, monkeypatch):
    monkeypatch.setattr(rewriter, 'NAMES', {
        'backend.market.market.fuel.edit': 'fuel.edit', 'backend.market.market.fuel.edit:a': 'fuel.a', 'backend.market.market.fuel.edit:b': 'fuel.b',
        'backend.app.exchange:Row': 'exchange.Row', 'backend.app.exchange:read': 'exchange.read'})
    text = (
        '"""Doc."""\nimport os\n\nfrom backend.app.exchange import Row, read  # noqa: F401\nfrom ..fuel import edit as fuel_edit  # noqa: E402  (why)\n'
        'from . import own\n\n\ndef f(row: Row) -> None:\n    from backend.market.market.fuel.edit import (\n        a,\n        b as c,  # said here\n    )\n\n\ndef g():\n    from backend.market.market.fuel.edit import a\n')
    new, person = _rewritten(rewriter, text)
    assert not person
    assert new == (
        '"""Doc."""\nimport os\n\nfrom backend.app.hook_registry.table import use\nfrom backend.app.exchange import Row  # noqa: F401\nfrom . import own\n\n'
        'read = use("exchange.read")\nfuel_edit = use("fuel.edit")  # (why)\n\n\ndef f(row: Row) -> None:\n    a = use("fuel.a")\n    c = use("fuel.b")  # said here\n\n\ndef g():\n    a = use("fuel.a")\n')
    assert _rewritten(rewriter, new) == (new, [])


def test_a_file_with_its_own_use_and_a_shared_line(rewriter, monkeypatch):
    monkeypatch.setattr(rewriter, 'NAMES', {'backend.market.market.fuel.edit': 'fuel.edit'})
    new, _ = _rewritten(rewriter, 'def f(use):\n    from ..fuel import edit\n    return edit\n')
    assert new == 'from backend.app.hook_registry.table import use as from_table\ndef f(use):\n    edit = from_table("fuel.edit")\n    return edit\n'
    text = 'import os; from ..fuel import edit\n'
    assert _rewritten(rewriter, text) == (text, ['backend/market/market/rules/a.py:1: shares its line with another statement'])
