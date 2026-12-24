"""The rules of the move on small made-up trees. Run: pytest scripts/structure_move/test_move.py"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from move import apply, main, prepare  # noqa: E402
from plan import Refused, Row, make, read_table, whole  # noqa: E402
from rewrite import Result, import_name, rewrite  # noqa: E402

SRC = "frontend/Ragnarok_default/src"
TREE = {
    "backend/__init__.py": "",
    "backend/paths.py": 'PART_FOLDERS: tuple[str, ...] = ("app",)\n',
    "backend/app/__init__.py": "",
    "backend/app/main.py": "from .core.session import store\nfrom .run.chain import runner\n",
    "backend/app/core/__init__.py": '"""The core."""\n',
    "backend/app/core/session/__init__.py": "",
    "backend/app/core/session/store.py": "X = 1\n",
    "backend/app/run/__init__.py": "",
    "backend/app/run/chain/__init__.py": "from .runner import go\n",
    "backend/app/run/chain/runner.py": "def go(): ...\n",
    "backend/app/run/chain/worker.py": "",
    "backend/app/run/chain/mixed.py": "from .runner import go\nfrom ...core.session import store\n",
    "backend/app/run/chain/data.json": "{}",
    "backend/pypsa/__init__.py": "",
    "backend/pypsa/rolling.py": "",
    "backend/pypsa/network/__init__.py": "def build(): ...\n",
    "backend/pypsa/network/serialize.py": "",
    "backend/pypsa/results/__init__.py": "",
    "backend/mcp/__init__.py": "",
    "backend/tests/__init__.py": "",
    "backend/tests/_helper.py": "",
    "backend/tests/fixtures/a.json": "{}",
    "backend/tests/test_chain.py": "",
    f"{SRC}/App.tsx": "",
    f"{SRC}/index.css": "",
    f"{SRC}/styles/a.css": "",
    f"{SRC}/lib/types/index.ts": "",
    f"{SRC}/features/run/chain/Card.tsx": "",
    f"{SRC}/features/run/chain/api.ts": "",
    f"{SRC}/features/run/chain/logic/sum.ts": "",
    f"{SRC}/features/run/chain/Mixed.tsx": "",
    "docs/a.md": "",
}
CHAIN, STAGE = "backend/app/run/chain", "backend/structure/chain"
SCREEN, STAGE_SCREEN = f"{SRC}/features/run/chain", f"{SRC}/structure/chain"
MOVES = {
    "backend/app/core/session/__init__.py": "backend/app/session/__init__.py",
    "backend/app/core/session/store.py": "backend/app/session/store.py",
    "backend/app/run/__init__.py": "backend/run/__init__.py",
    **{f"{CHAIN}/{n}": f"{STAGE}/{n}" for n in ("__init__.py", "worker.py", "data.json")},
    f"{CHAIN}/runner.py": f"{STAGE}/solve/chain_runner.py",
    "backend/pypsa/__init__.py": "backend/run/engine/__init__.py",
    "backend/pypsa/rolling.py": "backend/run/engine/rolling.py",
    "backend/pypsa/network/__init__.py": "backend/run/engine/network/__init__.py",
    "backend/pypsa/network/serialize.py": "backend/run/engine/network/serialize.py",
    "backend/pypsa/results/__init__.py": "backend/run/engine/results/__init__.py",
    "backend/tests/test_chain.py": "backend/tests/structure/test_chain.py",
    f"{SRC}/styles/a.css": f"{SRC}/app/styles/a.css",
    f"{SRC}/lib/types/index.ts": f"{SRC}/app/types/index.ts",
    f"{SCREEN}/Card.tsx": f"{STAGE_SCREEN}/Card.tsx",
    f"{SCREEN}/api.ts": f"{STAGE_SCREEN}/api.ts",
    f"{SCREEN}/logic/sum.ts": f"{SRC}/app/utils/sum.ts",
}
SPLIT = (f"{CHAIN}/mixed.py", f"{SCREEN}/Mixed.tsx")
MERGED = {"backend/app/core/__init__.py": "backend/app/__init__.py"}


def table(tree: dict[str, str] = TREE) -> list[Row]:
    rows = []
    for path in tree:
        if path in MOVES:
            rows.append(Row(path, (MOVES[path],), "move"))
        elif path in SPLIT:
            rows.append(Row(path, (path + "1", path + "2"), "split"))
        elif path in MERGED:
            rows.append(Row(path, (MERGED[path],), "merge"))
        elif path.startswith(("backend/app/", "backend/mcp/", "backend/tests/", SRC)):
            rows.append(Row(path, (path,), "stay"))
    return rows


PLAN = make(table(), list(TREE), {p: t for p, t in TREE.items() if p.endswith(".py")}, leave_split=True)


def new(path: str, source: str, result: Result | None = None) -> str:
    return rewrite(PLAN, path, source, result or Result())


@pytest.mark.parametrize(("package", "target", "said"), [
    ("backend.structure.chain", "backend.structure.chain.x", ".x"),
    ("backend.structure.chain", "backend.structure.chain", "."),
    ("backend.structure.chain", "backend.structure.other.x", "..other.x"),
    ("backend.structure.chain.deep", "backend.structure.other", "backend.structure.other"),
    ("backend.structure", "backend.app.session", "backend.app.session"),
    ("backend.structure.chain", "backend.structures.x", "backend.structures.x"),
])
def test_the_form_of_an_import(package: str, target: str, said: str) -> None:
    assert import_name(target, package) == said


@pytest.mark.parametrize(("path", "old", "want"), [
    # one, two and three dots; inside a function; a renamed module keeps the name the code uses
    (f"{CHAIN}/worker.py", "from .runner import go", "from .solve.chain_runner import go"),
    (f"{CHAIN}/worker.py", "from . import runner", "from .solve import chain_runner as runner"),
    (f"{CHAIN}/worker.py", "from ..chain import go", "from ..chain import go"),
    (f"{CHAIN}/worker.py", "from ...core.session import store as s", "from backend.app.session import store as s"),
    (f"{CHAIN}/worker.py", "def f():\n    from ....pypsa.rolling import a, b", "def f():\n    from backend.run.engine.rolling import a, b"),
    # two modules that part: two imports, each with its noqa, at the same depth
    (f"{CHAIN}/worker.py", "if 1:\n    from . import runner, data_, worker  # noqa: F401",
     "if 1:\n    from .solve import chain_runner as runner  # noqa: F401\n    from . import data_, worker  # noqa: F401"),
    # the order is kept, though two of three go to one package: importing a module may register something
    (f"{CHAIN}/worker.py", "from . import (  # noqa: F401\n    worker, runner,\n    data_)",
     "from . import worker  # noqa: F401\nfrom .solve import chain_runner as runner  # noqa: F401\nfrom . import data_  # noqa: F401"),
    # a name the package binds itself is a value, not the module of that name
    (f"{CHAIN}/worker.py", "from . import go", "from . import go"),
    # brackets and comments of an import stay when only the address changes
    (f"{CHAIN}/worker.py", "from ...core.session.store import (\n    X,  # why\n)", "from backend.app.session.store import (\n    X,  # why\n)"),
    ("backend/app/main.py", "from .core.session import store", "from .session import store"),
    ("backend/app/main.py", "from ..pypsa.network import build", "from backend.run.engine.network import build"),
    ("backend/app/main.py", "import backend.pypsa.rolling as r", "import backend.run.engine.rolling as r"),
    ("backend/tests/test_chain.py", "from ._helper import a", "from .._helper import a"),
    ("backend/tests/test_chain.py", "from backend.app.run.chain import runner, go",
     "from backend.structure.chain.solve import chain_runner as runner\nfrom backend.structure.chain import go"),
    # a split file stays; what it needs and who needs it are rewritten
    (f"{CHAIN}/mixed.py", "from .runner import go", "from backend.structure.chain.solve.chain_runner import go"),
    (f"{CHAIN}/worker.py", "from .mixed import a", "from backend.app.run.chain.mixed import a"),
    # nothing of ours
    (f"{CHAIN}/worker.py", "from pathlib import Path\nimport pypsa", "from pathlib import Path\nimport pypsa"),
])
def test_python_imports(path: str, old: str, want: str) -> None:
    assert new(path, old) == want


@pytest.mark.parametrize(("path", "old", "want"), [
    ("backend/app/main.py", 'import_module("backend.app.run.chain.worker")', 'import_module("backend.structure.chain.worker")'),
    ("backend/app/main.py", 'P = "backend.app.run.chain:go"', 'P = "backend.structure.chain:go"'),
    ("backend/app/main.py", 'APP = "backend.app.main:app"', 'APP = "backend.app.main:app"'),
    ("backend/tests/test_chain.py", 'patch("backend.app.run.chain.runner.go")', 'patch("backend.structure.chain.solve.chain_runner.go")'),
    ("backend/tests/test_chain.py", 'run([py, "-m", "backend.app.run.chain.worker"])', 'run([py, "-m", "backend.structure.chain.worker"])'),
    ("backend/tests/test_chain.py", 'X = "backend/app/run/chain/data.json"', 'X = "backend/structure/chain/data.json"'),
    ("backend/tests/test_chain.py", 'X = ROOT / "backend" / "app" / "run" / "chain" / "worker.py"', 'X = ROOT / "backend" / "structure" / "chain" / "worker.py"'),
    ("backend/tests/test_chain.py", 'X = "src/features/run/chain/api.ts"', 'X = "src/structure/chain/api.ts"'),
    ("backend/tests/test_chain.py", 'get("/api/run/chain/data.json")', 'get("/api/run/chain/data.json")'),
    (f"{CHAIN}/worker.py", '"""See :mod:`.runner` and :func:`...core.session.store.f`."""',
     '"""See :mod:`.solve.chain_runner` and :func:`backend.app.session.store.f`."""'),
    # folders counted from the file: the root, a folder that stays, a file that comes along
    ("backend/tests/test_chain.py", "R = Path(__file__).resolve().parents[2]", "R = Path(__file__).resolve().parents[3]"),
    ("backend/tests/test_chain.py", 'F = Path(__file__).parent / "fixtures" / "a.json"', 'F = Path(__file__).parents[1] / "fixtures" / "a.json"'),
    (f"{CHAIN}/worker.py", 'D = Path(__file__).with_name("data.json")', 'D = Path(__file__).with_name("data.json")'),
    (f"{CHAIN}/worker.py", 'D = Path(__file__).parent / "data.json"', 'D = Path(__file__).parent / "data.json"'),
    # a module named from its package stays right beside this file, and is spelled out when it is not
    (f"{CHAIN}/__init__.py", 'W = f"{__package__}.worker"', 'W = f"{__package__}.worker"'),
    (f"{CHAIN}/__init__.py", 'W = f"{__package__}.runner"', 'W = "backend.structure.chain.solve.chain_runner"'),
    # built from a variable: only the modules that went elsewhere are named, the others stay beside this file
    (f"{CHAIN}/__init__.py", 'def f(n): return load(f"{__package__}.{n}")\nf("runner"), f("worker")',
     'def f(n): return load({"runner": "backend.structure.chain.solve.chain_runner"}.get(n, f"{__package__}.{n}"))\nf("runner"), f("worker")'),
    # the published address: kept for plugin authors, new for the program
    ("docs/a.md", "`backend.pypsa.network` in backend/pypsa/rolling.py", "`backend.run.engine.network` in backend/run/engine/rolling.py"),
    # behind a variable for the root, behind an ellipsis, between escaped backticks
    ("backend/scripts/a.sh", 'run "$ROOT/backend/pypsa/rolling.py"', 'run "$ROOT/backend/run/engine/rolling.py"'),
    ("docs/a.md", "`frontend/.../features/run/chain/api.ts`", "`frontend/.../structure/chain/api.ts`"),
    ("docs/a.md", "`frontend/\u2026/src/features/run/chain/api.ts`", "`frontend/\u2026/src/structure/chain/api.ts`"),
    ("frontend/a.mjs", "p(`see \\`backend/pypsa/rolling.py\\`.`)", "p(`see \\`backend/run/engine/rolling.py\\`.`)"),
    ("docs/a.md", "[runner](../backend/app/run/chain/runner.py)", "[runner](../backend/structure/chain/solve/chain_runner.py)"),
])
def test_names_and_paths_in_text(path: str, old: str, want: str) -> None:
    assert new(path, old) == want


@pytest.mark.parametrize(("path", "old", "want"), [
    (f"{SCREEN}/Card.tsx", "import { a } from './api';", "import { a } from './api';"),
    (f"{SCREEN}/Card.tsx", "import { s } from './logic/sum';", "import { s } from 'app/utils/sum';"),
    (f"{SCREEN}/Card.tsx", "import type { T } from 'lib/types';", "import type { T } from 'app/types';"),
    (f"{SCREEN}/logic/sum.ts", "export { a } from '../api';", "export { a } from 'structure/chain/api';"),
    (f"{SCREEN}/Card.tsx", "jest.mock('features/run/chain/api');", "jest.mock('structure/chain/api');"),
    (f"{SCREEN}/Card.tsx", "jest.mock('./logic/sum', () => ({}));", "jest.mock('app/utils/sum', () => ({}));"),
    (f"{SCREEN}/Card.tsx", "const x = await import('./logic/sum');", "const x = await import('app/utils/sum');"),
    (f"{SCREEN}/Card.tsx", "type A = import('features/run/chain/api').A;", "type A = import('structure/chain/api').A;"),
    (f"{SCREEN}/Card.tsx", "import { m } from './Mixed';", "import { m } from 'features/run/chain/Mixed';"),
    (f"{SCREEN}/Mixed.tsx", "import { a } from './api';", "import { a } from 'structure/chain/api';"),
    (f"{SCREEN}/Card.tsx", "import React from 'react';", "import React from 'react';"),
    (f"{SRC}/index.css", '@import "./styles/a.css";', '@import "./app/styles/a.css";'),
    (f"{SCREEN}/Card.tsx", "path.join(__dirname, '../../../App.tsx')", "path.join(__dirname, '../../App.tsx')"),
])
def test_screen(path: str, old: str, want: str) -> None:
    assert new(path, old) == want


def test_what_cannot_be_resolved_is_reported() -> None:
    said = Result()
    source = ('A = "backend.app.core"\nB = "backend/app/run/gone.py"\nC = "run/chain"\n'
              'D = [p for d in ("app", "mcp") for p in d.rglob("*")]\nE = f"{__package__}.{D}.x" + "runner"\n')
    assert new(f"{CHAIN}/worker.py", source, said) == source
    assert sorted((x.line, x.code) for x in said.left) == [(1, True), (2, True), (3, True), (4, True), (5, True)]


def test_a_searched_folder_whose_files_scatter_is_reported() -> None:
    said = Result()
    text = 'for p in (ROOT / "backend/app/run/chain").rglob("*.py"): ...'
    assert new("backend/tests/test_chain.py", text, said) == text.replace("app/run/chain", "structure/chain")
    assert ["backend/app/run" in x.why for x in said.left] == [True]  # the split file stays there


def test_plugin_documents_keep_the_published_address() -> None:
    tree = {**TREE, "docs/plugin.md": ""}
    plan = make(table(tree), list(tree), {}, leave_split=True)
    text = "`backend.pypsa.network`, `backend.pypsa.rolling`"
    assert rewrite(plan, "docs/plugin.md", text, Result()) == "`backend.pypsa.network`, `backend.run.engine.rolling`"


@pytest.mark.parametrize(("change", "word"), [
    (lambda rows: rows[:-1], "no row"),
    (lambda rows: [*rows[1:], Row(rows[0].present, (rows[1].targets[0].upper(),), "move")], "same target"),
    (lambda rows: [*rows, Row("backend/app/none.py", ("backend/x/none.py",), "move")], "not tracked"),
])
def test_refusals(change, word: str) -> None:
    with pytest.raises(Refused) as no:
        make(change(table()), list(TREE), {}, leave_split=True)
    assert any(word in r for r in no.value.args[0])


def test_split_rows_refuse_without_the_flag() -> None:
    with pytest.raises(Refused) as no:
        make(table(), list(TREE), {}, leave_split=False)
    assert [r.split(":")[0] for r in no.value.args[0]] == ["split row left"] * 2


def test_split_rows_go_whole_to_the_first_target_with_the_other_flag() -> None:
    plan = make(whole(table()), list(TREE), {}, leave_split=False)
    assert [plan.new(p) for p in SPLIT] == [p + "1" for p in SPLIT] and not plan.left
    same = Row("backend/app/a.py", ("backend/app/a.py", "backend/b/a.py"), "split")
    assert whole([same]) == [Row(same.present, same.targets[:1], "stay")]


def test_a_split_file_that_stays_does_not_keep_the_engine_folder() -> None:
    tree = TREE | {"backend/pypsa/network_ops.py": ""}
    rows = [*table(), Row("backend/pypsa/network_ops.py", ("backend/run/engine/a.py", "backend/model/b.py"), "split")]
    plan = make(rows, list(tree), {}, leave_split=True)
    said = rewrite(plan, "backend/tests/test_chain.py", 'E = ROOT / "backend" / "pypsa"\nN = "backend/pypsa/network_ops.py"\n', Result())
    assert said == 'E = ROOT / "backend" / "run" / "engine"\nN = "backend/pypsa/network_ops.py"\n'


def test_the_package_of_a_split_file_that_stays_is_still_loaded_first() -> None:
    assert PLAN.first == {f"{CHAIN}/__init__.py": "backend.structure.chain"}


def test_the_tests_that_search_the_market_search_all_its_new_folders() -> None:
    said = new("backend/tests/test_market_rules.py", 'MARKET = REPO_ROOT / "backend/app/market"\nfor path in MARKET.rglob("*.py"): ...\n')
    assert '"structure/stages")]\nfor path in (p for folder in MARKET for p in folder.rglob("*.py")): ...' in said


def test_an_import_circle_is_opened_or_reported() -> None:
    path = "backend/app/market/project_finance/formulas.py"
    said = new(path, "from typing import Any\n\nfrom .inputs import Setup\n\nX = 1\n")
    assert said == ("from typing import TYPE_CHECKING, Any\n\nif TYPE_CHECKING:  # project_finance imports this file\n"
                    "    from backend.market.companies.project_finance.inputs import Setup\n\nX = 1\n")
    result = Result()
    new(path, "X = 1\n", result)
    assert ["CIRCLES" in x.why for x in result.left] == [True]


def test_a_table_line_that_cannot_be_read() -> None:
    with pytest.raises(Refused):
        read_table("present\ttarget\taction\nbackend/a.py\tbackend/b.py\tmvoe\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for path, text in TREE.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8", newline="\r\n")
    rows = ["present\ttarget\taction\twhat", *(f"{r.present}\t{' | '.join(r.targets)}\t{r.action}\t" for r in table())]
    (tmp_path / "docs/t.tsv").write_text("\n".join(rows), encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def test_the_whole_move(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(repo)
    cache = repo / CHAIN / "logic/__pycache__"
    assert main(["docs/t.tsv", "--leave-split", "--dry-run"]) == 0
    assert (repo / CHAIN / "runner.py").exists()
    assert not cache.exists()
    assert main(["docs/t.tsv", "--leave-split"]) == 0
    assert (repo / STAGE / "solve/chain_runner.py").exists()
    assert (repo / STAGE / "solve/__init__.py").exists()
    assert (repo / CHAIN / "mixed.py").exists()
    assert (repo / CHAIN / "__init__.py").exists(), "the folder of a split file stays a package"
    assert not (repo / "backend/app/core").exists()
    assert b"\r\n" in (repo / CHAIN / "mixed.py").read_bytes()
    assert '"structure"' in (repo / "backend/paths.py").read_text(encoding="utf-8")
    code = ("import backend.app.main, backend.pypsa.network as n, backend.pypsa.network.serialize as s, backend.run.engine.network as e\n"
            "from backend.pypsa import network\nfrom backend.pypsa.network import build\nassert build is e.build and n is network\n")
    subprocess.run([sys.executable, "-c", code], cwd=repo, check=True)
    assert main(["docs/t.tsv", "--leave-split"]) == 2  # not clean; and once committed the table no longer fits
    assert "REFUSED" in capsys.readouterr().err


def test_a_stop_half_way_can_be_undone(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(repo)
    (repo / ".git/info/exclude").write_text("chain_runner.py\n", encoding="utf-8")
    (repo / STAGE / "solve").mkdir(parents=True)
    (repo / STAGE / "solve/chain_runner.py").write_text("mine", encoding="utf-8")  # in the way, and Git does not show it
    with pytest.raises(FileExistsError):
        main(["docs/t.tsv", "--leave-split"])
    assert "git reset --hard HEAD" in capsys.readouterr().err
    subprocess.run("git add -A && git reset -q --hard HEAD", cwd=repo, check=True, shell=True, capture_output=True)
    (repo / STAGE / "solve/chain_runner.py").unlink()
    plan, changed, _, windows = prepare(repo, repo / "docs/t.tsv", leave_split=True)
    apply(repo, plan, changed, windows)
    assert (repo / STAGE / "solve/chain_runner.py").exists()
