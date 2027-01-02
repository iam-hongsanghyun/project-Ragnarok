"""The engine (``backend/run/engine``) imports no part: a part registers a hook and the engine asks the registry (docs/structure-map.md, section 4).

* no file of the engine imports a package of ``backend/app`` that is a part, at the top of the file or inside a function;
* where several parts act at one place of the engine, the order in which they once stood in the code is pinned.
"""
from __future__ import annotations

import ast
import sys
import threading
import types
from pathlib import Path

import pytest

from backend.app.hook_registry import engine_hooks
from backend.app.hook_registry import module_hooks as mh
from backend.paths import PART_FOLDERS, REPO_ROOT
from backend.tests import _import_graph as graph

ROOT = REPO_ROOT
ENGINE = ROOT / "backend" / "run" / "engine"
#: The parts, below ``backend/``. The engine stands in one of them, ``run``, so the other functions of that one are named.
PARTS = (*(p.replace('/', '.') for p in PART_FOLDERS if p not in ("app", "run")), *(f"run.{p.name}" for p in ENGINE.parent.iterdir() if p.is_dir() and p != ENGINE))
#: ``(file below backend/run/engine, imported module)`` that may stay, each with its reason in a comment.
ALLOWED: set[tuple[str, str]] = set()


def _imports(path: Path, text: str | None = None) -> set[str]:
    """Every absolute dotted name that ``path`` (or ``text`` in its place) imports, ``from a import b`` as ``a`` and ``a.b``."""
    package = path.relative_to(ROOT).with_suffix("").parts[:-1]
    tree = ast.parse(path.read_text(encoding="utf-8") if text is None else text)
    found = set(graph.table_places(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = ".".join((*(package[: len(package) - node.level + 1] if node.level else ()), *(node.module.split(".") if node.module else ())))
            found.add(base)
            found.update(f"{base}.{a.name}" for a in node.names)
    return found


def _within(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def _files() -> dict[str, Path]:
    return {p.relative_to(ENGINE).as_posix(): p for p in ENGINE.rglob("*.py")}


def test_no_file_of_the_engine_imports_a_part() -> None:
    found = {(name, m) for name, path in _files().items() for m in _imports(path) if any(_within(m, f"backend.{part}") for part in PARTS)}
    assert not found - ALLOWED, f"the engine asks the hook registry instead (backend/app/hook_registry/engine_hooks.py): {sorted(found - ALLOWED)}"
    assert not ALLOWED - found, f"no longer imported, so take it off the list: {sorted(ALLOWED - found)}"


@pytest.mark.parametrize(("text", "name"), [
    ("def f():\n    from ...market.market import fuel\n", "backend.market.market.fuel"),
    ("import backend.run.queue\n", "backend.run.queue"),
])
def test_the_guard_sees_an_import_inside_a_function_and_a_relative_one(text: str, name: str) -> None:
    assert name in _imports(ENGINE / "rolling.py", text)


#: Who acts at one place, in the order the calls had when the engine named them. A part that came later states its own place (``order``) and needs no line.
ORDER = {
    "workbook_upgrade": ["annual-budgets"],
    "horizon_step": ["annual-budgets"],
    "model_check": ["global-constraints", "consistency-check"],
    "replace_solve": ["power-flow", "market-sim", "contingency"],
    "solve_loop": ["iterative-expansion"],
    "after_solve": ["ac-feasibility"],
    "time_axis": ["carrier-output-cap", "fuel-prices"],
    "stored_results": ["fuel-contracts", "pollutants"],
}


@pytest.mark.parametrize("kind", ORDER)
def test_the_parts_act_in_the_order_they_had_in_the_engine(kind: str) -> None:
    assert [h.hook_id for h in mh.hooks(kind) if h.hook_id in ORDER[kind]] == ORDER[kind]
    assert set(mh.ENGINE_KINDS) <= set(ORDER)


def test_the_phase_shifters_are_read_before_every_study() -> None:
    assert mh.hooks("study")[0].hook_id == "phase-shifters"


def test_a_later_check_sees_the_errors_of_an_earlier_one_and_an_upgrade_says_whether_it_ran() -> None:
    with mh.isolated():
        assert engine_hooks.upgrade_workbook({"a": []}, None) == ({"a": []}, False)
        mh.register("workbook_upgrade", "u", lambda model, report: {**model, "b": []}, module="m")
        assert engine_hooks.upgrade_workbook({"a": []}, None) == ({"a": [], "b": []}, True)
        mh.register("model_check", "second", lambda ctx, errors, warnings: warnings.append(f"{len(errors)} before"), module="m", order=2)
        mh.register("model_check", "first", lambda ctx, errors, warnings: errors.append("wrong"), module="m", order=1)
        errors: list[str] = []
        warnings: list[str] = []
        engine_hooks.check_model(mh.RunContext(), errors, warnings)
        assert (errors, warnings) == (["wrong"], ["1 before"])


def test_a_second_thread_waits_until_every_part_is_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two requests may open an older project while the program starts: neither may find the registry half filled."""
    slow = types.ModuleType("slow_part_hooks")
    begun, go_on = threading.Event(), threading.Event()

    def load(name: str) -> types.ModuleType:
        begun.set()
        assert go_on.wait(10)
        mh.register("workbook_upgrade", "slow", lambda model, report: model, module="slow")
        return sys.modules.setdefault(name, slow)

    with mh.isolated():
        monkeypatch.setattr(mh, "hook_modules", lambda: [("slow", slow.__name__)])
        monkeypatch.setattr(mh, "_stray_hooks", lambda keys: [])
        monkeypatch.setattr(mh.importlib, "import_module", load)
        monkeypatch.setattr(mh, "_loaded", False)
        found: list[list[str]] = []
        first, second = (threading.Thread(target=lambda: found.append([h.hook_id for h in mh.hooks("workbook_upgrade")])) for _ in range(2))
        first.start()
        assert begun.wait(10)
        second.start()
        second.join(0.2)
        assert second.is_alive() and not found
        go_on.set()
        first.join(10)
        second.join(10)
    sys.modules.pop(slow.__name__, None)
    assert found == [["slow"], ["slow"]]


def test_a_workbook_stays_at_the_older_schema_when_no_part_moves_its_yearly_budgets() -> None:
    from backend.run.engine.network import cost_basis

    old = {"RAGNAROK_Schema": [{"ragnarok_schema_version": 2}], "generators": [{"name": "g", "e_sum_max": 5.0}]}
    with mh.isolated():
        out, _ = cost_basis.migrate_cost_basis(old)
    assert cost_basis.schema_version(out) == 2 and out["generators"][0]["e_sum_max"] == 5.0
    out, _ = cost_basis.migrate_cost_basis(old)
    assert cost_basis.schema_version(out) == cost_basis.CURRENT_SCHEMA_VERSION and "e_sum_max" not in out["generators"][0]
