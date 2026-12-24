"""No new import cycle between backend units, and no new use of another unit's private names.

The present cases stand in ``fixtures/import_cycles.txt`` and ``fixtures/private_imports.txt``. The lists only shrink: a new case
is refused, and a case that is gone must be deleted from its list. Never add a line; give the shared code a neutral place instead.
"""
from __future__ import annotations

import pytest

from backend.paths import BACKEND_DIR
from backend.tests import _import_graph as graph
from backend.tests._layout import LAYOUT

FIXTURES = BACKEND_DIR / 'tests' / 'fixtures'


def _listed(name: str) -> set[str]:
    return set((FIXTURES / name).read_text(encoding='utf-8').splitlines())


@pytest.fixture(scope='module')
def imports():
    return graph.read()


def test_no_new_import_joins_two_units_into_a_cycle(imports):
    edges, _ = imports
    assert graph.SET_ASIDE in edges, "the import is gone: delete SET_ASIDE"
    present, listed = graph.cycle_edges(edges), _listed('import_cycles.txt')
    new = [f'{edge}  at {", ".join(sorted(edges[tuple(edge.split(" -> "))]))}' for edge in sorted(present - listed)]
    assert not new, 'these imports lie on a new import cycle:\n' + '\n'.join(new)
    gone = sorted(listed - present)
    assert not gone, 'no longer on a cycle, delete from fixtures/import_cycles.txt:\n' + '\n'.join(gone)


def test_no_unit_takes_a_new_private_name_from_another(imports):
    _, present = imports
    listed = _listed('private_imports.txt')
    assert not present - listed, 'private names of another unit:\n' + '\n'.join(sorted(present - listed))
    assert not listed - present, 'gone, delete from fixtures/private_imports.txt:\n' + '\n'.join(sorted(listed - present))


def test_the_reader_sees_imports_in_functions_and_private_names(tmp_path):
    for path, text in {
        'backend/app/a/one/code.py': 'def f():\n    from ..two import code\n    return code._hidden\n',
        'backend/app/a/two/code.py': 'from ..one.code import f\nfrom ...b.three.code import _own\n',
        'backend/app/b/three/code.py': 'if TYPE_CHECKING:\n    from backend.app.a.one import code\n',
    }.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding='utf-8')
    (tmp_path / 'backend/app/a/two/__init__.py').write_text('', encoding='utf-8')
    today = LAYOUT._replace(top='backend/app', folders=('backend/app',), engine='backend/run/engine')
    edges, private = graph.read(tmp_path, today)
    assert graph.cycles(edges) == [{'a/one', 'a/two'}]
    assert graph.cycle_edges(edges) == {'a/one -> a/two', 'a/two -> a/one'}
    assert private == {'a/one <- app.a.two.code._hidden', 'a/two <- app.b.three.code._own'}


def test_the_reader_follows_the_list_of_folders(tmp_path):
    for path, text in {
        'backend/app/session/store.py': 'from backend.component.storage.plants import cost\n',
        'backend/component/storage/plants/cost.py': 'from ....run.engine.results.read import value\nfrom ....run.queue import queue\n',
        'backend/run/engine/results/read.py': 'from backend.app.session import store\nfrom ..rolling import _step\n',
        'backend/run/engine/rolling.py': 'from backend.mcp import server\n',
        'backend/run/queue/queue.py': 'from backend.elsewhere import x\n',
    }.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding='utf-8')
    parts = LAYOUT._replace(top='backend', folders=('backend/app', 'backend/component/storage', 'backend/run'), engine='backend/run/engine')
    assert parts.read == parts.folders  # the engine is inside a part: read once
    edges, private = graph.read(tmp_path, parts)
    assert set(edges) == {('app/session', 'storage/plants'), ('storage/plants', 'run/engine/results'), ('storage/plants', 'run/queue'),
                          ('run/engine/results', 'app/session'), ('run/engine/results', 'run/engine/rolling')}
    assert graph.cycles(edges) == [{'app/session', 'storage/plants', 'run/engine/results'}]
    assert private == {'run/engine/results <- run.engine.rolling._step'}
