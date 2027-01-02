"""The module contract: hooks are declared data, discovered by scanning, and the core never names a module.

Boundary guards (run on every pytest invocation):

* core -> module direction: the two core pipeline files may import only the allowlisted ``backend.app`` packages,
  each row justified; a stale row (no longer imported) also fails;
* no production code imports a compatibility shim, and the engine (``backend/run/engine``) holds none;
* no module imports the core pipeline root (``backend.run.engine.results`` / ``run_pypsa``);
* the registered surface is pinned by an anchor hash, so adding or moving a hook is a deliberate edit here;
* the host boots and solves with zero modules registered, and one module failing to load is reported and skipped.
"""
from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.hook_registry import module_hooks as mh
from backend.paths import PART_FOLDERS, REPO_ROOT, without_menu_folder
from backend.tests import _import_graph as graph

ROOT = REPO_ROOT
CORE_FILES = (
    "backend/run/engine/results/__init__.py",
    "backend/run/engine/network/__init__.py",
    "backend/run/engine/run_modes.py",
)

#: core file -> backend.app packages it may import, with the reason (a stale row fails the test).
CORE_TO_MODULE_ALLOWLIST: dict[str, dict[str, str]] = {
    "backend/run/engine/results/__init__.py": {
        "app/hook_registry": "the hook runner: the one door every module goes through",
        "app/expansion": "the growth limit of a carrier in a run with investment periods counts what is new",
        "app/utils": "helpers for a network that several parts share",
        "app/project_settings": "run settings, not a module: the limits the user set on a run's results",
        "app/setting_defaults": "run settings, not a module: the thresholds and the defaults of the settings",
    },
    "backend/run/engine/network/__init__.py": {
        "app/utils": "helpers for a network that several parts share",
        "app/retirement": "fom_cost per year into the cost of the run, and the age rule",
        "app/outages": "maintenance and partial outages of the run",
        "app/hook_registry": "runs the horizon_step and build_step hooks",
    },
    "backend/run/engine/run_modes.py": {"app/required_inputs": "the cost slack of an MGA run, stated once with the other required inputs"},
}

#: pinned sha256 of ``json.dumps(module_hooks.registered(), sort_keys=True)``: the registered-surface anchor.
REGISTERED_SURFACE_ANCHOR = "bbe8b75a675883b57f152fa009265a2a461a6819f901467bb765658ff35ed7ff"


def _anchor() -> str:
    return hashlib.sha256(json.dumps(mh.registered(), sort_keys=True).encode()).hexdigest()


def _package_of(path: Path) -> list[str]:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    return parts[:-1]


def _imported_modules(path: Path) -> set[str]:
    """Absolute dotted names every import in ``path`` refers to (relative imports resolved)."""
    pkg = _package_of(path)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set(graph.table_places(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg[: len(pkg) - (node.level - 1)]
                full = ".".join(base + ([node.module] if node.module else []))
            else:
                full = node.module or ""
            if full == "backend.app.hook_registry.table":
                continue  # every file may import the table; what it takes by name from it is in ``table_places``
            out.add(full)
            out.update(f"{full}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def _feature_of(dotted: str) -> str | None:
    """The ``<part>/<function>`` a dotted import names. None for a part itself (``from ..app import hook_registry`` also yields the full name,
    which is the one that counts), for the engine and for what is in no part."""
    parts = without_menu_folder(tuple(dotted.split(".")[1:]))
    if len(parts) < 2 or parts[0] not in {folder.rsplit("/", 1)[-1] for folder in PART_FOLDERS} or parts[:2] == ("run", "engine"):
        return None
    return f"{parts[0]}/{parts[1]}"


def _hooks_files() -> list[Path]:
    """Every ``hooks.py`` of the server, wherever it is: one in a folder the scan does not know is found here too."""
    return sorted(p for p in (ROOT / "backend").rglob("hooks.py") if "tests" not in p.parts)


def _production_files() -> list[Path]:
    return [p for p in (ROOT / "backend").rglob("*.py") if "/tests/" not in p.as_posix() and "__pycache__" not in str(p)]


def _shim_modules() -> set[str]:
    shims = set()
    for p in _production_files():
        if "Compatibility shim" in p.read_text(encoding="utf-8")[:300]:
            shims.add(".".join(_package_of(p) + ([] if p.name == "__init__.py" else [p.stem])))
    return shims


# ── registry mechanics ───────────────────────────────────────────────────────

def test_duplicate_hook_id_and_duplicate_payload_key_are_declare_time_errors() -> None:
    with mh.isolated():
        mh.register("study", "a", lambda ctx: {}, module="m1", payload_keys=("k",))
        with pytest.raises(mh.HookConflict, match="already registered"):
            mh.register("study", "a", lambda ctx: {}, module="m2")
        with pytest.raises(mh.HookConflict, match="already claimed"):
            mh.register("study", "b", lambda ctx: {}, module="m2", payload_keys=("k",))
        with pytest.raises(ValueError, match="unknown hook kind"):
            mh.register("nope", "c", lambda ctx: {}, module="m3")
        with pytest.raises(ValueError, match="only study / post_solve"):
            mh.register("guard", "d", lambda ctx: None, module="m3", payload_keys=("x",))


def test_order_comes_from_declared_data_not_registration_order() -> None:
    with mh.isolated():
        for hook_id, order in (("zeta", 5), ("alpha", 5), ("mid", 1), ("last", 9)):
            mh.register("guard", hook_id, lambda ctx: None, module="m", order=order)
        assert [h.hook_id for h in mh.hooks("guard")] == ["mid", "alpha", "zeta", "last"]  # (order, id)


def test_declared_study_keys_are_always_present_and_a_study_may_not_leave_one_out() -> None:
    with mh.isolated():
        mh.register("study", "s", lambda ctx: {}, module="m", payload_keys=("one", "two"))
        assert mh.run_studies(mh.RunContext()) == {"one": None, "two": None}


def test_constraint_contributions_compose_in_order_and_none_is_skipped() -> None:
    calls: list[str] = []
    with mh.isolated():
        mh.register("constraints", "b", lambda ctx: (lambda n, s: calls.append("b")), module="m", order=2)
        mh.register("constraints", "a", lambda ctx: (lambda n, s: calls.append("a")), module="m", order=1)
        mh.register("constraints", "skip", lambda ctx: None, module="m", order=3)
        mh.compose_constraints(mh.RunContext())(None, None)
    assert calls == ["a", "b"]


# ── discovery ────────────────────────────────────────────────────────────────

def test_discovery_loads_every_module_without_a_hardcoded_list() -> None:
    assert mh.diagnostics() == []
    expected = {".".join(p.relative_to(ROOT).with_suffix("").parts) for p in _hooks_files()}
    assert {name for _, name in mh.hook_modules()} == expected  # discovery finds exactly the hooks files
    registered_modules = {h["module"] for hooks in mh.registered().values() for h in hooks}
    # every directory that ships a hooks.py contributed at least one hook (module ids are the declared names)
    assert len(registered_modules) >= len(expected) - 7  # bidding, contracts, prices and rules are "market-studies"; policy/constraints and policy/limits are "constraints"; storage/plants registers a plant type and market/companies/build_limits a reader, tools/data/databases/openmeteo_renewable and tools/forge their operations on the log, and no hook
    assert {"reserves", "stochastic", "market-studies", "company", "adequacy", "constraints"} <= registered_modules


def test_a_module_that_fails_to_import_is_reported_and_skipped(tmp_path: Path) -> None:
    import backend.app as app_pkg

    pkg = tmp_path / "zz_broken_module"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "hooks.py").write_text("raise RuntimeError('boom at import')\n")
    app_pkg.__path__.append(str(tmp_path))
    try:
        with mh.isolated(empty=False):
            mh._loaded = False  # rescan: the real modules are cached in sys.modules, only the broken one runs
            mh._diagnostics.clear()
            mh.load_modules()
            found = [d for d in mh.diagnostics() if d["module"] == "zz_broken_module"]
            assert found and "boom at import" in found[0]["error"]
            assert mh.hooks("study")  # the other modules still registered
            with pytest.raises(HTTPException, match=r"zz_broken_module.*boom at import"):  # but no run leaves it out in silence
                mh.run_guards(mh.RunContext())
            mh._diagnostics.clear()
    finally:
        app_pkg.__path__.remove(str(tmp_path))
        sys.modules.pop("backend.app.zz_broken_module", None)
        sys.modules.pop("backend.app.zz_broken_module.hooks", None)


def _write_package(path: Path, hooks_source: str | None = None) -> None:
    path.mkdir(parents=True)
    (path / "__init__.py").write_text("")
    if hooks_source is not None:
        (path / "hooks.py").write_text(hooks_source)


def _rescan_with(tmp_path: Path) -> None:
    """Rescan discovery with ``tmp_path`` as an extra ``backend.app`` folder (the caller restores the registry)."""
    mh._loaded = False  # the real modules are cached in sys.modules; only the temporary ones run
    mh._diagnostics.clear()
    mh.load_modules()


def _forget(prefix: str) -> None:
    for name in [m for m in sys.modules if m == prefix or m.startswith(prefix + ".")]:
        sys.modules.pop(name, None)


def test_a_module_inside_a_group_is_discovered_and_its_hooks_run(tmp_path: Path) -> None:
    import backend.app as app_pkg

    group = tmp_path / "zz_group"
    _write_package(group)
    _write_package(
        group / "zz_feature",
        "from backend.app.hook_registry import module_hooks as mh\n"
        "mh.register('study', 'zz-grouped-probe', lambda ctx: {'zzGrouped': 1}, module='zz-grouped',\n"
        "            payload_keys=('zzGrouped',))\n",
    )
    _write_package(tmp_path / "zz_flat", "from backend.app.hook_registry import module_hooks as mh\n"
                   "mh.register('guard', 'zz-flat-probe', lambda ctx: None, module='zz-flat')\n")
    app_pkg.__path__.append(str(tmp_path))
    try:
        keys = dict(mh.hook_modules())
        assert keys["zz_group/zz_feature"] == "backend.app.zz_group.zz_feature.hooks"
        assert keys["zz_flat"] == "backend.app.zz_flat.hooks"
        assert "zz_group" not in keys  # a group without hooks of its own is not a module
        with mh.isolated(empty=True):  # only the temporary modules register: the real ones are already imported
            _rescan_with(tmp_path)
            assert mh.diagnostics() == []
            assert "zz-grouped-probe" in {h.hook_id for h in mh.hooks("study")}
            assert "zz-flat-probe" in {h.hook_id for h in mh.hooks("guard")}
            assert mh.run_studies(mh.RunContext())["zzGrouped"] == 1
    finally:
        app_pkg.__path__.remove(str(tmp_path))
        _forget("backend.app.zz_group")
        _forget("backend.app.zz_flat")


def test_only_a_whole_missing_folder_counts_as_absent() -> None:
    """A function or a part may be removed; a file that is missing in a folder that stands is a fault."""
    assert all(mh._is_absent(name) for name in ("backend.market.market.nothing", "backend.market.market", "backend.market"))
    assert not any(mh._is_absent(name) for name in ("backend.market.market.fuel.nothing", "backend.nothing", "pandas", None))
    with mh.part_may_be_absent():
        raise ModuleNotFoundError("gone", name="backend.market.market.nothing")
    with pytest.raises(ModuleNotFoundError), mh.part_may_be_absent():
        raise ModuleNotFoundError("a fault", name="backend.market.market.fuel.nothing")


def test_a_module_that_needs_a_removed_function_goes_with_it_and_runs_go_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.app as app_pkg

    _write_package(tmp_path / "zz_needs_another", "from backend.app.hook_registry import module_hooks as mh\n"
                   "mh.register('study', 'zz', lambda ctx: {}, module='zz', payload_keys=('zzKey',))\nimport backend.market.market.nothing\n")
    app_pkg.__path__.append(str(tmp_path))
    monkeypatch.setattr(mh, "_left_out", {})
    try:
        with mh.isolated(empty=False):
            _rescan_with(tmp_path)
            assert mh.left_out() == {"zz_needs_another": "backend.market.market.nothing"}
            assert "zz" not in [h.hook_id for h in mh.hooks("study")] and not mh.diagnostics()
            mh.register("study", "other", lambda ctx: {}, module="m", payload_keys=("zzKey",))  # its key is free again
    finally:
        app_pkg.__path__.remove(str(tmp_path))
        _forget("backend.app.zz_needs_another")


def test_the_app_gets_the_routes_of_every_module_that_can_give_them(monkeypatch: pytest.MonkeyPatch) -> None:
    def needs(name: str) -> Any:
        raise ModuleNotFoundError("gone", name=name)

    monkeypatch.setattr(mh, "_left_out", {})
    monkeypatch.setattr(mh, "_diagnostics", [])
    with mh.isolated():
        mh.register("routes", "a", lambda: ["router"], module="a")
        mh.register("routes", "b", lambda: needs("backend.market.market.nothing"), module="b")
        mh.register("routes", "c", lambda: needs("backend.market.market.fuel.nothing"), module="c")
        assert list(mh.routers()) == ["router"]
        assert set(mh.left_out()) == {"b"} and [d["module"] for d in mh.diagnostics()] == ["c"]


def test_hooks_that_discovery_cannot_reach_are_reported_not_silently_skipped(tmp_path: Path) -> None:
    import backend.app as app_pkg

    no_init = tmp_path / "zz_noinit" / "feature"
    no_init.mkdir(parents=True)  # a group folder without __init__.py: not a package, so not importable
    (no_init / "__init__.py").write_text("")
    (no_init / "hooks.py").write_text("raise RuntimeError('not importable')\n")
    app_pkg.__path__.append(str(tmp_path))
    try:
        with mh.isolated(empty=False):
            _rescan_with(tmp_path)
            reported = {d["module"]: d["error"] for d in mh.diagnostics()}
            assert "zz_noinit/feature/hooks.py" in reported
            assert "not found by discovery" in reported["zz_noinit/feature/hooks.py"]
            mh._diagnostics.clear()
    finally:
        app_pkg.__path__.remove(str(tmp_path))
        _forget("backend.app.zz_noinit")


def test_the_scan_reads_a_list_of_roots_at_any_depth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import backend

    must_not_run = "raise RuntimeError('the scan imports nothing')\n"
    for folder, hooks in {
        "zz_market": None, "zz_market/fuel": must_not_run, "zz_market/companies": None, "zz_market/companies/ledger": must_not_run,
        "zz_run": None, "zz_run/engine": None, "zz_run/engine/a": None, "zz_run/engine/a/b": must_not_run,
        "zz_other": None, "zz_other/feature": must_not_run,
    }.items():
        _write_package(tmp_path / folder, hooks)
        (tmp_path / folder / "__init__.py").write_text(must_not_run)
    _write_package(tmp_path / "zz_run/queue")
    _write_package(tmp_path / "zz_run/queue/hooks", must_not_run)  # hooks as a package; what is inside it is no module of its own
    (tmp_path / "zz_run/loose/deep").mkdir(parents=True)  # no __init__.py: cannot be imported
    (tmp_path / "zz_run/loose/deep/hooks.py").write_text(must_not_run)
    monkeypatch.setattr(backend, "__path__", [*backend.__path__, str(tmp_path)])

    roots = ("backend.zz_run", "backend.zz_market", "backend.zz_missing")
    found = mh.hook_modules(roots)
    assert found == [
        ("zz_market/companies/ledger", "backend.zz_market.companies.ledger.hooks"),
        ("zz_market/fuel", "backend.zz_market.fuel.hooks"),
        ("zz_run/engine/a/b", "backend.zz_run.engine.a.b.hooks"),
        ("zz_run/queue", "backend.zz_run.queue.hooks"),
    ]
    assert not [m for m in sys.modules if m.startswith("backend.zz_")]
    assert mh._stray_hooks({name for _, name in found}, roots) == ["zz_run/loose/deep/hooks.py", "zz_run/queue/hooks/hooks.py"]

    monkeypatch.setattr(mh, "PART_FOLDERS", ("app", "zz_run", "zz_market"))  # the default list: one entry for each part
    everything = dict(mh.hook_modules())
    assert dict(found).items() <= everything.items() and "retirement" in everything


@pytest.mark.parametrize(
    ("dotted", "feature"),
    [
        ("backend.app.some_feature", "app/some_feature"),
        ("backend.app.some_feature.part", "app/some_feature"),
        ("backend.market.policy.carbon.some_feature.term", "policy/carbon"),
        ("backend.run.queue", "run/queue"),
        ("backend.run.engine.results", None),
        ("backend.paths.REPO_ROOT", None),
        ("backend.app", None),
    ],
)
def test_the_core_rule_reads_the_feature_at_either_depth(dotted: str, feature: str | None) -> None:
    assert _feature_of(dotted) == feature


# ── the host runs with zero modules ──────────────────────────────────────────

def _tiny_model() -> dict[str, list[dict[str, Any]]]:
    snaps = [f"2025-01-01T{h:02d}:00:00" for h in range(2)]
    return {
        "buses": [{"name": "b0", "v_nom": 1.0}],
        "carriers": [{"name": "gas", "co2_emissions": 0.4}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "generators": [{"name": "g", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0}],
        "loads": [{"name": "load", "bus": "b0", "p_set": 50.0}],
        "loads-p_set": [{"snapshot": s, "load": 50.0} for s in snaps],
    }


def test_the_host_builds_solves_and_stores_with_zero_modules_registered() -> None:
    from backend.run.engine.results import run_pypsa

    scenario = {"discountRate": 0.0, "carbonPrice": 0.0}
    full = run_pypsa(_tiny_model(), scenario, {})
    with mh.isolated(empty=True):
        bare = run_pypsa(_tiny_model(), scenario, {})
    assert bare["summary"] and bare["outputs"]
    assert bare["generatorEnergy"] == full["generatorEnergy"]  # the core read is unchanged by module absence
    module_keys = set(full) & set(mh.declared_payload_keys())
    assert module_keys and not (module_keys & set(bare)), "an absent module must leave no result block behind"


def test_a_module_that_contributes_a_study_appears_in_the_payload_through_discovery_only() -> None:
    from backend.run.engine.results import run_pypsa

    with mh.isolated(empty=True):
        mh.register("study", "probe", lambda ctx: {"probe": {"buses": len(ctx.network.buses)}}, module="probe",
                    payload_keys=("probe",))
        result = run_pypsa(_tiny_model(), {"discountRate": 0.0}, {})
    assert result["probe"] == {"buses": 1}


# ── boundary guards ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("core_file", CORE_FILES)
def test_core_imports_only_allowlisted_modules_and_no_row_is_stale(core_file: str) -> None:
    imported = {_feature_of(m) for m in _imported_modules(ROOT / core_file) if m.startswith("backend.")}
    imported.discard(None)
    allowed = set(CORE_TO_MODULE_ALLOWLIST[core_file])
    assert imported <= allowed, f"{core_file} imports module(s) not on the allowlist: {sorted(imported - allowed)}"
    assert allowed <= imported, f"stale allowlist row(s) for {core_file}: {sorted(allowed - imported)}"


def test_the_core_pipeline_names_no_module_result_key() -> None:
    declared = set(mh.declared_payload_keys())
    for core_file in CORE_FILES:
        text = (ROOT / core_file).read_text(encoding="utf-8")
        named = sorted(k for k in declared if f'"{k}"' in text)
        assert not named, f"{core_file} hardcodes module-owned result keys {named}; they belong to the module's hook"


def test_no_production_code_imports_a_compatibility_shim() -> None:
    shims = _shim_modules()  # may be empty: step 0.3 of the module map deleted the old engine shims
    offenders = []
    for p in _production_files():
        if "Compatibility shim" in p.read_text(encoding="utf-8")[:300]:
            continue
        hit = _imported_modules(p) & shims
        if hit:
            offenders.append((str(p.relative_to(ROOT)), sorted(hit)))
    assert not offenders, f"import the real module, not the shim: {offenders}"


def test_the_engine_holds_no_compatibility_shim() -> None:
    engine = {m for m in _shim_modules() if m.startswith("backend.run.engine.")}
    assert not engine, f"module map step 0.3 deleted the engine shims; import the real module instead of adding {sorted(engine)}"


def test_no_module_imports_the_core_pipeline_root() -> None:
    offenders = []
    for hooks_file in _hooks_files():
        for p in hooks_file.parent.rglob("*.py"):
            for m in _imported_modules(p):
                if m == "backend.run.engine.results" or m.startswith("backend.run.engine.results.run_pypsa"):
                    offenders.append((str(p.relative_to(ROOT)), m))
    # `from backend.run.engine.results import dispatch` style imports resolve to the submodule, which is fine.
    offenders = [o for o in offenders if o[1] == "backend.run.engine.results"
                 and "import run_pypsa" in (ROOT / o[0]).read_text(encoding="utf-8")]
    assert not offenders, f"a module reaches into the core run loop: {offenders}"


def test_the_registered_surface_anchor_is_pinned() -> None:
    assert _anchor() == REGISTERED_SURFACE_ANCHOR, (
        "the registered hook surface changed; if deliberate, update REGISTERED_SURFACE_ANCHOR to "
        f"{_anchor()} and the module list in docs/module.md"
    )
