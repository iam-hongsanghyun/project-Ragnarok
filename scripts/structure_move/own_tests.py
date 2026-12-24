"""Four tests that describe the old folders: file, old text, new text. Written for ``structure`` at b5c54225.

When a text is not found, the report names it and the test needs a look by hand. They hold for the tree right after the move; items 5 to 8 of
``docs/structure-map.md`` that cut a file with hooks add a name to ``MODULES`` (``limits``).
"""
from __future__ import annotations

_HOOKS = "backend/tests/test_module_hooks.py"
_ENGINE = "backend/tests/test_engine_imports_no_part.py"
_BASELINE = "backend/tests/test_engine_parts_baseline.py"
_COVERAGE = "backend/tests/test_mcp_coverage.py"
#: A module is named by the folder that holds its ``hooks.py``.
_KEYS = {
    "adequacy": "reliability", "capacity_market": "capacity", "demand_response": "flexible", "ev_fleet": "ev", "fuel_costs": "fuel",
    "line_expansion": "expansion", "model_check": "check", "network_security": "security", "physical_risk": "climate_risk",
}

OWN_TESTS = (
    # the core rule: a unit is <part>/<function>, and the engine may import only what is listed
    (_HOOKS, "from backend.paths import REPO_ROOT\n", "from backend.paths import PART_FOLDERS, REPO_ROOT\n"),
    (_HOOKS, '"core/hook_registry": "the hook runner', '"app/hook_registry": "the hook runner'),
    (_HOOKS, '"core/settings": "run settings', '"app/utils": "helpers for a network that several parts share",\n        "app/project_settings": "run settings'),
    (_HOOKS, '"core/hook_registry": "runs the horizon_step', '"app/utils": "helpers for a network that several parts share",\n        "app/outages": "maintenance and partial outages of the run",\n        "app/hook_registry": "runs the horizon_step'),
    (_HOOKS, '''#: The groups of the module map (docs/module-map.md): ``backend.app.<group>.<feature>``.
GROUPS = ("core", "model", "modules", "run", "studies", "results", "risk")


def _feature_of(dotted: str) -> str | None:
    """The ``backend.app`` feature a dotted import names: ``feature`` or ``group/feature`` (None for the package or a group:
    ``from ..app.modules import carbon_pricing`` also yields the full name, which is the one that counts)."""
    parts = dotted.split(".")
    if len(parts) < 3:
        return None
    if parts[2] in GROUPS:
        return f"{parts[2]}/{parts[3]}" if len(parts) >= 4 else None
    return parts[2]
''', '''def _feature_of(dotted: str) -> str | None:
    """The ``<part>/<function>`` a dotted import names. None for a part itself (``from ..app import hook_registry`` also yields the full name,
    which is the one that counts), for the engine and for what is in no part."""
    parts = dotted.split(".")
    if len(parts) < 3 or parts[1] not in PART_FOLDERS or parts[1:3] == ["run", "engine"]:
        return None
    return f"{parts[1]}/{parts[2]}"
'''),
    (_HOOKS, 'if m.startswith("backend.app.")}', 'if m.startswith("backend.")}'),
    (_HOOKS, 'len(expected) - 1  # physical_risk registers under "physical-risk"',
     'len(expected) - 3  # bidding, contracts, prices and rules register together, as "market-studies"'),
    (_HOOKS, '"run/chain" in everything', '"retirement" in everything'),
    (_HOOKS, '''        ("backend.app.some_feature", "some_feature"),
        ("backend.app.some_feature.part", "some_feature"),
        ("backend.app.modules.carbon_pricing", "modules/carbon_pricing"),
        ("backend.app.modules.carbon_pricing.objective.term", "modules/carbon_pricing"),
        ("backend.app.core.hooks", "core/hooks"),
        ("backend.app", None),
        ("backend.app.modules", None),
''', '''        ("backend.app.some_feature", "app/some_feature"),
        ("backend.app.some_feature.part", "app/some_feature"),
        ("backend.policy.carbon.some_feature.term", "policy/carbon"),
        ("backend.run.queue", "run/queue"),
        ("backend.run.engine.results", None),
        ("backend.paths.REPO_ROOT", None),
        ("backend.app", None),
'''),
    # the tools of each module with hooks
    *((_COVERAGE, f'    "{old}": {{"inputs"', f'    "{new}": {{"inputs"') for old, new in _KEYS.items()),
    (_COVERAGE, '    "market_studies": {"inputs"', '    **dict.fromkeys(("bidding", "contracts", "prices", "rules"), {"inputs"'),
    (_COVERAGE, '"describe_studies", "optimize_procurement")},', '"describe_studies", "optimize_procurement")}),'),
    # the engine and the parts
    (_ENGINE, "from pathlib import Path\n\nimport pytest\n", "from pathlib import Path\n\nimport pytest\n\nfrom backend.paths import PART_FOLDERS, REPO_ROOT"),
    (_ENGINE, '* the files below ``backend/pypsa`` that belong to a part already (they move with it) are imported by no file of the engine;\n', ""),
    (_ENGINE, "ROOT = Path(__file__).resolve().parents[2]\n", "ROOT = REPO_ROOT\n"),
    (_ENGINE, '''#: Today's folders of the parts below ``backend/app``.
PARTS = ("modules", "model", "studies", "market", "risk", "run")
''', '''#: The parts, below ``backend/``. The engine stands in one of them, ``run``, so the other functions of that one are named.
PARTS = (*(p for p in PART_FOLDERS if p not in ("app", "run")), *(f"run.{p.name}" for p in ENGINE.parent.iterdir() if p.is_dir() and p != ENGINE))
'''),
    (_ENGINE, '''#: Files below ``backend/pypsa`` that go to a part (docs/structure-map.tsv).
OF_A_PART = (
    "ac_feasibility", "chain.handoff", "chain.paths", "chain.periods", "chain.sddp", "chain.sddp_model", "chain.settings", "chain.water_cuts",
    "chain.water_values", "iterative_expansion", "network.pandapower_env", "network.pypsa_io", "results.contingency", "results.phase_shift",
    "results.power_flow",
)
''', ""),
    (_ENGINE, 'any(_within(m, f"backend.app.{part}") for part in PARTS)', 'any(_within(m, f"backend.{part}") for part in PARTS)'),
    (_ENGINE, '''def test_no_file_of_the_engine_imports_a_file_that_goes_to_a_part() -> None:
    own = {f"{m.replace('.', '/')}.py" for m in OF_A_PART}
    assert own <= set(_files()), f"moved or gone, so take it off the list: {sorted(own - set(_files()))}"
    found = {
        (name, m) for name, path in _files().items() if name not in own
        for m in _imports(path) if any(_within(m, f"backend.pypsa.{part}") for part in OF_A_PART)
    }
    assert not found, f"the engine imports a file of a part: {sorted(found)}"


''', ""),
    (_ENGINE, r'''("def f():\n    from ..app.modules import fuel_costs\n", "backend.app.modules.fuel_costs")''',
     r'''("def f():\n    from ...market import fuel\n", "backend.market.fuel")'''),
    (_ENGINE, 'in _imports(ENGINE / "network_ops.py", text)', 'in _imports(ENGINE / "rolling.py", text)'),
    # no test counts parent folders
    (_BASELINE, "from backend.app.core.session.payloads import RunPayload\n", "from backend.app.session.payloads import RunPayload\nfrom backend.paths import BACKEND_DIR\n"),
    (_BASELINE, 'Path(__file__).parent / "fixtures" / "engine_parts_baseline.json"', 'BACKEND_DIR / "tests" / "fixtures" / "engine_parts_baseline.json"'),
)
