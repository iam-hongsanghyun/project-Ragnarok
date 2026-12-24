"""The one table of the backend (``backend/app/hook_registry/table.py``) and what still goes past it. The how-to: ``docs/hook-tree.md``.

``fixtures/direct_imports.txt`` (a function takes from another) and ``fixtures/core_direct_imports.txt`` (the core takes from a function) only shrink:
a new case is refused, and a case that is gone must be deleted (``python -m backend.tests._hook_tree shrink``). Never add a line.
"""
from __future__ import annotations

import ast
import subprocess
import sys
from collections import Counter, defaultdict

import pytest

from backend.app.hook_registry.table import TABLE, use
from backend.paths import REPO_ROOT
from backend.tests import _hook_tree as tree
from backend.tests import _import_graph as graph
from backend.tests._layout import LAYOUT

TABLE_FILE = REPO_ROOT / 'backend' / 'app' / 'hook_registry' / 'table.py'
#: The files of the core that name functions because they join them. The rest of the core and the engine ask the hooks (``module_hooks``).
JOINS = {'backend/app/main.py', 'backend/app/run_store.py'}
#: Files that load a module by a name worked out while running, so the lists cannot show what they load.
LOADS_BY_VARIABLE = {
    'backend/app/hook_registry/module_hooks.py': 'finds every hooks.py by scan',
    'backend/app/hook_registry/table.py': 'the table itself',
    'backend/structure/stages/market_clock/parts.py': 'the connections of a market run; an environment variable can name a function outside this repository',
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


def _wrong_lines(table: dict[str, str], files, layout=LAYOUT) -> list[str]:
    wrong, folder_of, name_of = [], defaultdict(set), defaultdict(set)
    for name, place in table.items():
        first, _, what = name.partition('.')
        module, _, item = place.partition(':')
        target = tuple(module.split('.'))
        if not first or not what.isidentifier():
            wrong.append(f'{name}: a name is <function>.<what>')
        if target not in files or layout.below_top(target) is None:
            wrong.append(f'{name}: {module} is no module of a function folder or of the core')
            continue
        if any(part.startswith('_') for part in (*target, *item.split('.')) if part):
            wrong.append(f'{name}: {place} is private; give it a public name in its own function first')
        folder = '.'.join(target if files[target].name == '__init__.py' else target[:-1])
        folder_of[first].add(folder)
        name_of[place].add(name)
    wrong += [f'{first}: stands for several folders, {sorted(found)}' for first, found in folder_of.items() if len(found) > 1]
    wrong += [f'{place}: has several names, {sorted(found)}' for place, found in name_of.items() if len(found) > 1]
    firsts = defaultdict(set)
    for first, found in folder_of.items():
        for folder in found:
            firsts[folder].add(first)
    return wrong + [f'{folder}: has several first names, {sorted(found)}' for folder, found in firsts.items() if len(found) > 1]


def test_every_place_is_in_a_function_or_the_core_and_has_one_name():
    assert not (wrong := _wrong_lines(TABLE, graph.module_files())), '\n'.join(wrong)


@pytest.mark.parametrize('name', sorted(TABLE))
def test_every_name_gives_a_real_object(name):
    assert use(name) is not None


@pytest.mark.parametrize(('table', 'said'), [
    ({'fuel': 'backend.market.fuel.routes'}, '<function>.<what>'),
    ({'fuel.x': 'backend.market.nothing:x'}, 'no module'),
    ({'fuel.x': 'pandas:x'}, 'no module'),
    ({'fuel.x': 'backend.mcp.server:x'}, 'no module'),
    ({'fuel.x': 'backend.market.fuel.routes:_x'}, 'private'),
    ({'log.a': 'backend.demand.log.hooks', 'log.b': 'backend.model.log.hooks'}, 'several folders'),
    ({'fuel.a': 'backend.market.fuel.routes', 'costs.b': 'backend.market.fuel.edit'}, 'several first names'),
    ({'fuel.a': 'backend.market.fuel.edit', 'fuel.b': 'backend.market.fuel.edit'}, 'several names'),
])
def test_a_wrong_line_is_refused(table, said):
    assert said in '\n'.join(_wrong_lines(table, graph.module_files()))


def test_an_unknown_name_says_where_the_table_is():
    with pytest.raises(KeyError, match='hook_registry/table.py'):
        use('no.such_name')


def test_the_table_reads_the_place_at_every_call(monkeypatch):
    from backend.structure.horizon.stochastic import scenarios
    monkeypatch.setattr(scenarios, 'apply_scenarios', 'replaced')
    assert use('stochastic.apply_scenarios') == 'replaced'


def test_the_table_imports_the_standard_library_and_the_core_only():
    own = [i.target for i in graph.repository()[0] if i.path == TABLE_FILE.relative_to(REPO_ROOT).as_posix()]
    assert own
    wrong = ['.'.join(t) for t in own if t[0] not in sys.stdlib_module_names and t[:2] != ('backend', 'app')]
    assert not wrong, f'the table loads a place when its name is asked for, and imports nothing: {wrong}'
    loads = "import sys, backend.app.hook_registry.table; print([m for m in sys.modules if m.startswith('backend.')])"
    out = subprocess.run([sys.executable, '-X', 'utf8', '-c', loads], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
    parts = [m for m in ast.literal_eval(out) if graph.function_of(tuple(m.split('.')), graph.module_files())]
    assert not parts, f'importing the table loads {parts}'


# ── who uses it, and who goes past it ────────────────────────────────────────


@pytest.mark.parametrize('name', [tree.FUNCTIONS, tree.CORE])
def test_no_new_import_goes_past_the_table(name):
    now, old = tree.direct(tree.present())[name], tree.listed(name)
    new = [f'{case}  (line {now[case].line})\n    write use("{tree.suggested()[now[case].place]}"), and in the table:\n'
           f'    "{tree.suggested()[now[case].place]}": "{now[case].place}",' for case in sorted(now.keys() - old)]
    assert not new, 'take it by its name in backend/app/hook_registry/table.py (docs/hook-tree.md):\n' + '\n'.join(new)
    gone = sorted(old - now.keys())
    assert not gone, f'gone, run `python -m backend.tests._hook_tree shrink` to delete from fixtures/{name}:\n' + '\n'.join(gone)


def test_every_name_asked_for_is_in_the_table_and_every_name_is_used():
    asked = defaultdict(set)
    for path in graph.module_files().values():
        for line, name in graph.table_calls(list(ast.walk(ast.parse(path.read_text(encoding='utf-8'))))):
            asked[name].add(f'{path.relative_to(REPO_ROOT).as_posix()}:{line}')
    assert None not in asked, f'write the name out, use("<function>.<what>"), or nobody finds the use: {asked[None]}'
    assert not (unknown := {name: places for name, places in asked.items() if name not in TABLE}), f'not in the table: {unknown}'
    assert not (idle := sorted(TABLE.keys() - asked.keys())), f'nobody uses these lines of the table, delete them: {idle}'


def test_a_function_imports_its_own_files_and_the_core_plainly():
    files = graph.module_files()
    wrong = []
    for i in graph.repository()[0]:
        source, target = graph.function_of(i.source, files), graph.function_of(i.target, files)
        if i.how == 'table' and (target is None or source == target):
            wrong.append(f'{i.path}:{i.line}: {i.place}')
    assert not wrong, 'the table is for what belongs to another function; import these:\n' + '\n'.join(wrong)


def test_the_core_and_the_engine_ask_the_hooks_and_not_the_table():
    files = graph.module_files()
    asks = {i.path for i in graph.repository()[0] if i.how == 'table' and graph.function_of(i.source, files) is None}
    assert not asks - JOINS, 'the part registers a hook with the core (backend/app/hook_registry/module_hooks.py)'


def test_no_file_hides_what_it_loads():
    unread = graph.repository()[1]
    assert not (new := unread - LOADS_BY_VARIABLE.keys()), f'importlib with a name the lists cannot read; use the table: {sorted(new)}'
    assert not (gone := LOADS_BY_VARIABLE.keys() - unread), f'delete from LOADS_BY_VARIABLE: {sorted(gone)}'


def test_the_reader_sees_every_way_past_the_table(tmp_path):
    for path, text in {
        'backend/app/main.py': 'from backend.market.fuel import routes\nuse = 1\n',
        'backend/run/engine/solve.py': 'import backend.market.fuel.plan\n',
        'backend/market/fuel/__init__.py': '',
        'backend/market/fuel/plan.py': 'from . import routes\nfrom backend.run.engine import solve\nfrom backend.app import main\n',
        'backend/market/fuel/routes.py': 'import importlib\ndef f(name):\n    return importlib.import_module(name)\n',
        'backend/market/rules/a.py': (
            'from typing import TYPE_CHECKING\nfrom importlib import import_module\nfrom backend.app.hook_registry.table import use\n'
            'if TYPE_CHECKING:\n    from backend.market.fuel.plan import Plan\n'
            'def f():\n    from ..fuel import plan\n    import_module("backend.market.fuel.routes")\n    import_module("..fuel.plan", __package__)\n'
            '    __import__("backend.settings.keys")\n    return use("fuel.plan")\n'
            'PLACES = {"run": "backend.market.fuel.plan:run"}\n'),
        'backend/settings/keys.py': 'import_module(f"{__package__}.{x}")\nimport_module(f"other.{x}")\n',
        'backend/settings/more.py': 'from . import keys\nimport_module(f"backend.{x}")\n',
    }.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding='utf-8')
    table = {'fuel.plan': 'backend.market.fuel.plan'}
    read, unread = graph.imports(tmp_path, LAYOUT, table)
    found = tree.uses(read, tmp_path)
    assert {(u.user, u.used, u.line, u.place, u.how) for u in found if u.user} == {
        ('market/rules', 'market/fuel', 5, 'backend.market.fuel.plan:Plan', 'import'),
        ('market/rules', 'market/fuel', 7, 'backend.market.fuel.plan', 'import'),
        ('market/rules', 'market/fuel', 8, 'backend.market.fuel.routes', 'importlib'),
        ('market/rules', 'market/fuel', 9, 'backend.market.fuel.plan', 'importlib'),
        ('market/rules', 'settings', 10, 'backend.settings.keys', 'importlib'),
        ('market/rules', 'market/fuel', 11, 'backend.market.fuel.plan', 'table'),
        ('market/rules', 'market/fuel', 12, 'backend.market.fuel.plan:run', 'text'),
    }
    assert {(u.used, u.path) for u in found if u.user is None} == {
        ('market/fuel', 'backend/app/main.py'), ('market/fuel', 'backend/run/engine/solve.py')}
    assert unread == {'backend/market/fuel/routes.py', 'backend/settings/more.py'}


def test_a_private_name_of_a_module_from_the_table_still_counts(tmp_path, monkeypatch):
    monkeypatch.setitem(graph.TABLE, 'fuel.plan', 'backend.market.fuel.plan')
    for path, text in {
        'backend/market/fuel/plan.py': '',
        'backend/market/rules/a.py': 'from backend.app.hook_registry.table import use\nplan = use("fuel.plan")\nplan._own()\n',
    }.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding='utf-8')
    edges, private = graph.read(tmp_path)
    assert set(edges) == {('market/rules', 'app/hook_registry')}
    assert private == {'market/rules <- market.fuel.plan._own'}


def test_names_follow_the_scheme():
    assert tree.names_for(['backend.structure.horizon.stochastic.scenarios:apply_scenarios', 'backend.generation.outages.routes',
                           'backend.market.contracts.tariff_rules:RULES', 'backend.market.contracts.refund_rules:RULES']) == {
        'backend.structure.horizon.stochastic.scenarios:apply_scenarios': 'stochastic.apply_scenarios',
        'backend.generation.outages.routes': 'outages_generation.routes',
        'backend.market.contracts.tariff_rules:RULES': 'contracts_market.tariff_rules_RULES',
        'backend.market.contracts.refund_rules:RULES': 'contracts_market.refund_rules_RULES',
    }
