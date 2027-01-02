"""Module hook registry: how a backend module plugs into a run without the core knowing it.

The core ``run_pypsa`` is *build -> optimize -> store*. Anything PyPSA lacks (operating reserves, custom
constraints, market studies, adequacy Monte Carlo, ...) lives in a module package ``backend/<part>/<function>/``
that processes user data and hands it to PyPSA as a declared constraint or reads the solved network back as a
study. A module declares what it contributes by registering hooks from its ``hooks.py``; the core discovers
those files (:func:`load_modules`, a scan at any depth below the folders of ``backend.paths.PART_FOLDERS`` for
packages that have a ``hooks`` submodule) and never imports a module by name.

Hook kinds, in the order a run reaches them:

``submit``
    ``fn(data: dict) -> dict`` at submit time (``_resolve_payload_model``): may rewrite the run payload
    (scenario overrides, physical-risk uplift, session RFNBO settings) before it is frozen into the queue.
``guard``
    ``fn(ctx)`` before the network is built: refuse (HTTP 400) a combination the module cannot honour.
``build_step``
    ``fn(ctx)`` inside ``build_network`` after the sheets are loaded: a module's rewiring of the workbook
    (demand response). ``ctx.network`` is the network under construction.
``constraints``
    ``prepare(ctx) -> callable | None`` once per run, before the solve (resolve a plan, raise a 400); the
    returned ``extra_functionality(n, snapshots)`` contribution is composed into the one hook PyPSA calls.
``replace_solve``
    ``fn(ctx) -> dict | None`` after the build: return a finished result payload to take over the run
    (rule-based market simulation); ``None`` lets the solve proceed.
``post_solve``
    ``fn(ctx) -> dict`` straight after the solve, before the core reads the network (the stochastic
    collapse to a representative scenario). The returned keys join the payload. A module that added its
    own objective term appends ``{"label", "value"}`` (the term at the solution) to ``ctx.objective_terms``;
    the core lists it in the cost breakdown, so the reported total matches the objective.
``diagnose``
    ``fn(ctx) -> {"headline": str, "text": str} | None`` when a solve came back unusable (infeasible, or load
    unserved): explain WHY from the built network. The first hook that answers wins; the core words the error.
``hint``
    ``fn(ctx) -> str | None`` when a solve, or a window of a rolling run, has no solution: a rule of this module that
    may be the cause and the setting that relaxes it. Read from the options alone; every hook's sentence is shown.
``study``
    ``fn(ctx) -> dict`` after the core has read the solved network: a study whose result keys join the
    payload. Every declared ``payload_keys`` entry is present in the payload (``None`` when the study did
    not run), so a client never sees a key appear and disappear.

``retirement_part``
    ``fn() -> Part``, not a step of a run: a part of the program names the assets that are its own to the one calculation of retirement
    (:mod:`backend.app.retirement.parts`).
``expansion_part``
    The same for the one calculation of expansion (:mod:`backend.app.expansion.parts`).
``submit_check``
    ``fn(data) -> [options] | None``: what the ``submit`` hooks of the module would refuse (a 400), without a change of the run, so the list of
    run choices can ask it. A module that divides the run returns the options its parts are solved with.
``run_choice``
    Not a step of a run: ``fn() -> [RunChoice]``, what the module lets a run solve, how, or what it adds.
``flow_module``
    Not a step of a run: ``fn() -> FlowModule``, what the module offers to Flow: its inputs, of which a Flow holds cases (:mod:`backend.run.flow.cases`).
``run_setting`` and ``inputs``
    Not steps of a run: what a module states about itself, its run settings and its sheets (:mod:`.statements`).
``study_index``
    Not a step of a run: ``fn() -> [Study]`` (:mod:`.statements`): what a user can read of the results of a run, and what switches it on.
``routes``
    ``fn() -> [APIRouter]``: the addresses of the module. The app adds them after those of the core (:func:`routers`).
``shutdown``
    ``fn()`` when the server stops.
``option_choices``
    ``fn() -> [row]``: options of a run as rows with ``path`` and, where only some words are allowed, ``allowed``; ``backend/app/required_inputs/choices.py`` refuses
    any other word.
``outage_part``
    The same for the one calculation of outages and maintenance (:mod:`backend.app.outages.parts`).
``log_part``
    The same for the logs of what was applied to the model (:mod:`backend.app.log.parts`).
``health``
    ``fn() -> (name, block, is_problem)`` for ``GET /api/health``, not a step of a run: the state of a part as its own block of the report.

Further kinds, by which the engine asks at other fixed places (the upgrade of a workbook, the model check, the length of the run, a solve in rounds,
a check after the solve, a changed time axis, a run read back): :mod:`.engine_hooks`.

Contract rules (kept here once; ``docs/module.md`` links to this file):

* Ordering comes from the declared ``order`` and the hook id (stable tiebreak), never import order.
* A second claim on the same (kind, hook id) or on the same payload key is a declare-time error.
* One module failing to import is reported in :func:`diagnostics` and skipped, so the app still starts and models can
  be edited. A run is refused until it loads (:func:`run_guards`): solved without it, the run would silently leave out
  what the module adds. The host runs with zero modules (a run then builds, solves and stores, with no constraints and
  no study payload).
* The hooks only see :class:`RunContext`; a module must not reach into the core's private helpers.
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util
import logging
import pkgutil
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

PART_FOLDERS = use("paths.PART_FOLDERS")
without_menu_folder = use("paths.without_menu_folder")

_log = logging.getLogger(__name__)

#: Where the engine asks the parts besides the kinds above: see :mod:`.engine_hooks`, which also runs them.
ENGINE_KINDS = ("workbook_upgrade", "model_check", "horizon_step", "solve_loop", "after_solve", "time_axis", "stored_results")
KINDS = ("submit", "guard", "build_step", "constraints", "replace_solve", "post_solve", "study", "diagnose", "hint", "retirement_part", "expansion_part", "outage_part", "log_part", "option_choices", "health", "run_choice", "submit_check", "flow_module", "run_setting", "inputs", "study_index", "routes", "shutdown", *ENGINE_KINDS)
#: Kinds whose hooks return keys of the result.
PAYLOAD_KINDS = ("study", "post_solve", "after_solve")


class HookConflict(ValueError):
    """Two modules claimed the same hook id or the same payload key (a declare-time error)."""


@dataclass
class RunContext:
    """What a hook may read about the run. Fields fill in as the run progresses; a hook uses only the
    ones its phase guarantees (``guard``: options only; ``study``: everything)."""

    model: dict[str, list[dict[str, Any]]] | None = None
    scenario: dict[str, Any] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    network: Any = None  # pypsa.Network (built, and solved from ``post_solve`` on)
    owner_column: str = "owner"
    emissions_factors: dict[str, float] = field(default_factory=dict)
    snapshot_count: int = 0
    snapshot_weight: float = 1.0
    solver_options: dict[str, Any] = field(default_factory=dict)
    oo: Any = None  # parsed optimise options
    io_api: str = "direct"
    pathway: Any = None
    rolling: Any = None
    stochastic: Any = None
    sampling: Any = None
    sclopf_enabled: bool = False
    pf_enabled: bool = False
    contingency_enabled: bool = False
    mga_enabled: bool = False
    # Per-run scratch space a module may use to hand data from its ``constraints`` hook to its ``study`` hook.
    state: dict[str, Any] = field(default_factory=dict)
    # Module-declared objective terms evaluated at the solution (post_solve): [{"label", "value"}].
    objective_terms: list[dict[str, Any]] = field(default_factory=list)
    # Ends a run that is only built (backend/run/engine/prepare.py): ``(network, notes, is_problem)``. None = an ordinary run.
    before_solve: Callable[[Any, list[str], bool], None] | None = None
    # Solves another model the way this run is solved: ``(model, scenario, options) -> payload``. The core sets it, so that
    # a module which needs a run of its own during this one does not reach into the pipeline.
    solve_other: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None

    @property
    def currency(self) -> str:
        """The symbol of the project's currency, as the run was given it."""
        currency = use("utils.currency")

        return currency.of_run(self.options)

    def about_to_solve(self, *, is_problem: bool) -> None:
        """Everything is built and the run starts to compute now. ``is_problem``: ``network.model`` is what it solves.
        A ``replace_solve`` hook that takes over calls this first."""
        if self.before_solve is not None:
            self.before_solve(self.network, self.notes, is_problem)

    def last_step(self, extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
        """``extra_functionality`` followed by :meth:`about_to_solve`: the problem is complete when it returns."""
        if self.before_solve is None:
            return extra_functionality

        def hook(n: Any, snapshots: Any) -> None:
            extra_functionality(n, snapshots)
            self.before_solve(n, self.notes, True)

        return hook

    @property
    def incompatible_modes(self) -> list[str]:
        """Names of the core study/solve modes active in this run (for a module's exclusivity guard)."""
        names = {
            "rolling horizon": self.rolling is not None and bool(getattr(self.rolling, "enabled", False)),
            "stochastic": self.stochastic is not None and bool(getattr(self.stochastic, "enabled", False)),
            "security-constrained": self.sclopf_enabled,
            "sampled-block": self.sampling is not None and bool(getattr(self.sampling, "enabled", False)),
            "power-flow": self.pf_enabled,
            "contingency": self.contingency_enabled,
        }
        return [k for k, v in names.items() if v]


Sheets = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class FlowModule:
    """What a module offers to Flow (hook kind ``flow_module``): the inputs of which a Flow can hold cases, and what is solved below one."""

    module_id: str
    label: str
    #: Its own sheets. *Show all* and *Keep the values of now* take them whole.
    sheets: tuple[str, ...] = ()
    #: Sheet -> the columns that together are the name of a row. A sheet that is not here has ``name``.
    keys: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: Its settings, by their names in the run settings.
    settings: tuple[str, ...] = ()
    entry: str = ""  # its entry in the experimental register; empty = it is not experimental
    #: What a solve box below it solves (the name of the run choice) and the block of options that ``enabled`` switches on. Empty: what the box says already.
    solves: str = ""
    option: str = ""
    #: ``fn(model) -> sheet -> names``: its rows in the sheets that it shares with others.
    rows: Callable[[Sheets], dict[str, set[str]]] | None = None
    #: ``fn(sheet, rows) -> rows``: the same rows with the names that the user may leave blank filled in.
    named: Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]] | None = None
    #: ``fn(model before, model after) -> what is wrong now and was not before``, one sentence each.
    check: Callable[[Sheets, Sheets], list[str]] | None = None


@dataclass(frozen=True)
class RunChoice:
    """One thing a run can solve, or one condition of a solve (hook kind ``run_choice``).

    The list asks the run's own checks whether it can be chosen (:mod:`backend.run.scenarios.run_choices`); no rule stands here.
    """

    choice_id: str
    #: ``what`` (a run has exactly one; only for what is a solve of its own), ``how`` or ``add`` (conditions of the solve), or ``model``: part of the model and no choice, shown with :attr:`holds`.
    group: str
    label: str
    hint: str = ""
    place: str = ""  # where the screen has it, in words
    item: str = ""  # the id of that page
    option: str = ""  # the block of a run's options that ``enabled`` switches on
    way: str = "queue"  # what starts it: ``queue``, ``chain``, ``companies`` or ``flow``
    entry: str = ""  # its entry in the experimental register; empty = the one that holds ``option``
    #: What a run can refuse only after the network is built or solved, or what it leaves out without a refusal.
    notes: tuple[str, ...] = ()
    #: What the way of this choice does not have (``dryRun``, ``forceLp``, ``exportLp``, ``queueNext``, ``scenario``) and why.
    without: dict[str, str] = field(default_factory=dict)
    #: Why it takes none of the choices of ``how`` and ``add``; empty = it takes them where the checks let it.
    alone: str = ""
    #: ``fn(session_id) -> reasons``: for a way with checks of its own.
    check: Callable[[str], list[str]] | None = None
    #: ``fn(model, scenario, options) -> text``: what of it is in the run; empty = nothing.
    holds: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], str] | None = None


@dataclass(frozen=True)
class Hook:
    kind: str
    hook_id: str
    module: str
    order: int
    fn: Callable[..., Any]
    payload_keys: tuple[str, ...] = ()


_hooks: dict[str, dict[str, Hook]] = {k: {} for k in KINDS}
_claimed_keys: dict[str, str] = {}
_loaded = False
#: Another thread waits until every module is in; the loading thread itself may ask again.
_load_lock = threading.RLock()
_diagnostics: list[dict[str, str]] = []
_left_out: dict[str, str] = {}


def register(
    kind: str,
    hook_id: str,
    fn: Callable[..., Any],
    *,
    module: str,
    order: int = 100,
    payload_keys: tuple[str, ...] = (),
) -> Hook:
    """Declare a hook. Raises :class:`HookConflict` on a duplicate (kind, id) or payload key."""
    if kind not in _hooks:
        raise ValueError(f"unknown hook kind {kind!r}; expected one of {KINDS}")
    if payload_keys and kind not in PAYLOAD_KINDS:
        raise ValueError("only " + " / ".join(PAYLOAD_KINDS) + " hooks declare payload_keys")
    if hook_id in _hooks[kind]:
        raise HookConflict(f"{kind} hook {hook_id!r} is already registered by module {_hooks[kind][hook_id].module!r}")
    for key in payload_keys:
        if key in _claimed_keys:
            raise HookConflict(f"payload key {key!r} is already claimed by hook {_claimed_keys[key]!r}")
    hook = Hook(kind, hook_id, module, order, fn, tuple(payload_keys))
    _hooks[kind][hook_id] = hook
    for key in payload_keys:
        _claimed_keys[key] = hook_id
    return hook


def hooks(kind: str) -> list[Hook]:
    """Registered hooks of a kind, ordered by (order, hook id)."""
    load_modules()
    return sorted(_hooks[kind].values(), key=lambda h: (h.order, h.hook_id))


def registered() -> dict[str, list[dict[str, Any]]]:
    """Declared hooks as data (for docs and the contract test): kind -> [{id, module, order, payloadKeys}]."""
    return {
        kind: [
            {"id": h.hook_id, "module": h.module, "order": h.order, "payloadKeys": list(h.payload_keys)}
            for h in hooks(kind)
        ]
        for kind in KINDS
    }


def declared_payload_keys() -> tuple[str, ...]:
    """Every payload key a hook declares."""
    load_modules()
    return tuple(sorted(_claimed_keys))


# ── discovery ────────────────────────────────────────────────────────────────

def _is_absent(name: str | None) -> bool:
    """Whether a module of this name is missing because a whole part or a whole function folder is not there.

    A file that is missing inside a folder that stands is a fault of the program, and so is a name that is none of its folders.
    """
    parts = {f"backend.{folder.replace('/', '.')}" for folder in PART_FOLDERS}
    above = {part.rpartition(".")[0] for part in parts} - {"backend"}
    return name is not None and (name in parts | above or name.rpartition(".")[0] in parts)


@contextlib.contextmanager
def part_may_be_absent() -> Iterator[None]:
    """Passes over the block when the folder of a whole part or function is not there, so what uses it if it is there works without it."""
    try:
        yield
    except ModuleNotFoundError as exc:
        if not _is_absent(exc.name):
            raise


def routers() -> Iterator[Any]:
    """The routers of every module (hook kind ``routes``), in the order of the hooks.

    Like a ``hooks.py`` that does not load, a module whose routes do not load has none and the app starts: it is recorded in :func:`left_out` where a
    function that it needs is not there, else in :func:`diagnostics`.
    """
    for hook in hooks("routes"):
        try:
            found = hook.fn()
        except Exception as exc:  # noqa: BLE001 - a broken module is reported and skipped
            if isinstance(exc, ModuleNotFoundError) and _is_absent(exc.name):
                _log.info("module %s has no routes: it needs %s, which is not here", hook.module, exc.name)
                _left_out.setdefault(hook.module, str(exc.name))
                continue
            _log.exception("module %s failed to load its routes", hook.module)
            _diagnostics.append({"module": hook.module, "error": f"routes: {type(exc).__name__}: {exc}"})
            continue
        yield from found


def _part_dirs(roots: Iterable[str] | None) -> Iterator[tuple[str, Path]]:
    """``(package, folder)`` of every part, without importing the part. A part that is not there is passed over."""
    for name in [f"backend.{folder.replace('/', '.')}" for folder in PART_FOLDERS] if roots is None else roots:
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError as exc:  # the folder above the part is not there
            if not name.startswith(f"{exc.name}."):
                raise
            spec = None
        for folder in (spec.submodule_search_locations or ()) if spec else ():
            yield name, Path(folder)


def _module_key(package: str) -> str:
    """``backend.structure.stages.chain`` -> ``structure/stages/chain``; ``backend.component.storage.plants`` -> ``storage/plants``."""
    return "/".join(without_menu_folder(tuple(package.removeprefix("backend.").split(".")))).removeprefix("app/")


def hook_modules(roots: Iterable[str] | None = None) -> list[tuple[str, str]]:
    """Every module that ships hooks, as ``(module key, dotted hooks module)``, in key order.

    A module is a package at any depth below a root that has a ``hooks`` submodule (a file or a package). Its key is
    its path below ``backend/``, without ``app/`` and without the folder of the menu. Found by directory content without importing anything, so a folder
    is never imported just to look inside it.

    Args:
        roots: Dotted names of the packages to look below. Default: the folders of ``backend.paths.PART_FOLDERS``.
    """
    found: dict[str, str] = {}  # dotted hooks module -> key: a folder reached twice counts once

    def scan(package: str, folder: Path) -> None:
        for child in pkgutil.iter_modules([str(folder)]):
            name = f"{package}.{child.name}"
            if child.name == "hooks":
                found[name] = _module_key(package)
            elif child.ispkg:
                scan(name, folder / child.name)

    for package, folder in _part_dirs(roots):
        scan(package, folder)
    return sorted((key, name) for name, key in found.items())


def _stray_hooks(names: set[str], roots: Iterable[str] | None = None) -> list[str]:
    """``hooks.py`` files below the roots whose module is not in ``names``: a folder above them has no ``__init__.py``."""
    stray: list[str] = []
    for package, root in _part_dirs(roots):
        for path in sorted([*root.rglob("hooks.py"), *root.rglob("hooks/__init__.py")]):
            rel = path.relative_to(root)
            if "__pycache__" in rel.parts:
                continue
            module = rel.with_suffix("").parts if path.name == "hooks.py" else rel.parent.parts
            if ".".join((package, *module)) not in names:
                stray.append("/".join(filter(None, (_module_key(package) if package != "backend.app" else "", rel.as_posix()))))
    return stray


def load_modules() -> None:
    """Import the hooks of every module :func:`hook_modules` finds (once, in key order).

    A module that needs another function whose folder is not there goes with it (:func:`left_out`).
    A module whose ``hooks`` fails to import is recorded in :func:`diagnostics` and skipped, so one bad
    module never takes the host down. A ``hooks.py`` that discovery cannot reach (a folder above it has no
    ``__init__.py``) is logged as a warning and recorded in :func:`diagnostics` too, so a moved module never
    disappears without a word. The scan is by directory content, not a hardcoded list.
    """
    global _loaded
    with _load_lock:
        if _loaded:
            return
        _loaded = True

        found = hook_modules()
        for key, name in found:
            try:
                importlib.import_module(name)
            except ModuleNotFoundError as exc:
                _forget(name)
                if _is_absent(exc.name):
                    _log.info("module %s is left out: it needs %s, which is not here", key, exc.name)
                    _left_out[key] = str(exc.name)
                else:
                    _log.exception("module %s failed to load its hooks", key)
                    _diagnostics.append({"module": key, "error": f"{type(exc).__name__}: {exc}"})
            except Exception as exc:  # noqa: BLE001 - a broken module is reported and skipped
                _log.exception("module %s failed to load its hooks", key)
                _diagnostics.append({"module": key, "error": f"{type(exc).__name__}: {exc}"})
        for rel in _stray_hooks({name for _, name in found}):
            _log.warning("module hooks %s are not loaded: a folder above them has no __init__.py", rel)
            _diagnostics.append({"module": rel, "error": "not found by discovery: every folder above it needs an __init__.py"})


def _forget(name: str) -> None:
    """Take out what a ``hooks`` module registered before its import failed, so a module is there whole or not at all."""
    for registered_hooks in _hooks.values():
        for hook_id in [i for i, hook in registered_hooks.items() if hook.fn.__module__ == name]:
            for key in registered_hooks.pop(hook_id).payload_keys:
                _claimed_keys.pop(key, None)


def left_out() -> dict[str, str]:
    """Modules that are left out because a module that they need is not there: module key -> what is missing. That is no fault, so a run goes on."""
    load_modules()
    return dict(_left_out)


def diagnostics() -> list[dict[str, str]]:
    """Modules that failed to load their hooks (empty when every module loaded)."""
    load_modules()
    return list(_diagnostics)


@contextlib.contextmanager
def isolated(empty: bool = True) -> Iterator[None]:
    """Temporarily swap the registry (tests: an empty host, or a throwaway module)."""
    global _loaded
    load_modules()
    saved = ({k: dict(v) for k, v in _hooks.items()}, dict(_claimed_keys), _loaded)
    if empty:
        for k in _hooks:
            _hooks[k] = {}
        _claimed_keys.clear()
    try:
        yield
    finally:
        _hooks.clear()
        _hooks.update(saved[0])
        _claimed_keys.clear()
        _claimed_keys.update(saved[1])
        _loaded = saved[2]


# ── runners (what the core calls) ────────────────────────────────────────────

def run_submit(data: dict[str, Any]) -> dict[str, Any]:
    """Pass the run payload dict through every ``submit`` hook, in order."""
    for h in hooks("submit"):
        data = h.fn(data)
    return data


def guard_refusals(ctx: RunContext) -> list[HTTPException]:
    """What every ``guard`` hook refuses, in order (empty = nothing): one module's missing value does not hide that of another.

    An error of another kind is raised, unless a guard before it refused: it may then be a result of that fault, and comes back once it is mended."""
    found: list[HTTPException] = []
    for h in hooks("guard"):
        try:
            h.fn(ctx)
        except HTTPException as exc:
            found.append(exc)
        except ValueError as exc:
            found.append(HTTPException(status_code=400, detail=str(exc)))
        except Exception:
            if not found:
                raise
            _log.warning("guard %s could not be run after another one refused the run", h.hook_id, exc_info=True)
    return found


def run_guards(ctx: RunContext) -> None:
    """Run every ``guard`` hook (before the build) and raise ``HTTPException`` with all that they refuse.

    Refuses the run itself when a module did not load: its constraints would be missing from the problem."""
    if broken := diagnostics():
        raise HTTPException(
            status_code=500,
            detail="The run was stopped because a module did not load, and what it adds would be left out: "
                   + "; ".join(f"{d['module']} ({d['error']})" for d in broken),
        )
    if refused := guard_refusals(ctx):
        raise refused[0] if len(refused) == 1 else HTTPException(
            status_code=refused[0].status_code, detail=" ".join(dict.fromkeys(str(exc.detail) for exc in refused)))


def run_build_steps(ctx: RunContext) -> None:
    """Run every ``build_step`` hook against ``ctx.network``."""
    for h in hooks("build_step"):
        h.fn(ctx)


def compose_constraints(ctx: RunContext) -> Callable[[Any, Any], None]:
    """Prepare every ``constraints`` hook, and return the one ``extra_functionality(n, snapshots)``.

    A module's ``prepare(ctx)`` runs now (so a bad plan is a 400 before the solve) and returns its
    contribution, or ``None`` when it has nothing to add for this run.
    """
    parts = [fn for fn in (h.fn(ctx) for h in hooks("constraints")) if fn is not None]

    def extra_functionality(n: Any, snapshots: Any) -> None:
        for part in parts:
            part(n, snapshots)

    return extra_functionality


def run_replace_solve(ctx: RunContext) -> dict[str, Any] | None:
    """First ``replace_solve`` hook that returns a payload wins; ``None`` when none takes over."""
    for h in hooks("replace_solve"):
        result = h.fn(ctx)
        if result is not None:
            return result
    return None


def run_payload_hooks(kind: str, ctx: RunContext, *args: Any) -> dict[str, Any]:
    """Run every hook of ``kind`` as ``fn(ctx, *args)``; returns their keys, the declared ones ``None`` when not given."""
    out: dict[str, Any] = {}
    for h in hooks(kind):
        produced = h.fn(ctx, *args) or {}
        for key in h.payload_keys:
            out.setdefault(key, None)
        out.update(produced)
    return out


def run_post_solve(ctx: RunContext) -> dict[str, Any]:
    """Run the ``post_solve`` hooks; returns their payload keys."""
    return run_payload_hooks("post_solve", ctx)


def run_studies(ctx: RunContext) -> dict[str, Any]:
    """Run the ``study`` hooks; returns their payload keys (declared keys default to ``None``)."""
    return run_payload_hooks("study", ctx)


def run_diagnose(ctx: RunContext) -> dict[str, str] | None:
    """Explanation of a failed solve from the first ``diagnose`` hook that has one (``headline`` and ``text``)."""
    for h in hooks("diagnose"):
        diag = h.fn(ctx)
        if diag:
            return diag
    return None


def run_hints(ctx: RunContext) -> str:
    """What every ``hint`` hook says about a solve without a solution, as one text (empty when none has anything to say)."""
    return " ".join(text for h in hooks("hint") if (text := h.fn(ctx)))
