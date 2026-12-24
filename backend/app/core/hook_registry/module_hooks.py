"""Module hook registry: how a backend module plugs into a run without the core knowing it.

The core ``run_pypsa`` is *build -> optimize -> store*. Anything PyPSA lacks (operating reserves, custom
constraints, market studies, adequacy Monte Carlo, ...) lives in a module package ``backend/app/<group>/<module>/``
that processes user data and hands it to PyPSA as a declared constraint or reads the solved network back as a
study. A module declares what it contributes by registering hooks from its ``hooks.py``; the core discovers
those files (:func:`load_modules`, a scan of ``backend/app/<feature>/`` and ``backend/app/<group>/<feature>/``
packages that have a ``hooks`` submodule) and
never imports a module by name.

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
import logging
import pkgutil
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import HTTPException

_log = logging.getLogger(__name__)

#: Where the engine asks the parts besides the kinds above: see :mod:`.engine_hooks`, which also runs them.
ENGINE_KINDS = ("workbook_upgrade", "model_check", "horizon_step", "solve_loop", "after_solve", "time_axis", "stored_results")
KINDS = ("submit", "guard", "build_step", "constraints", "replace_solve", "post_solve", "study", "diagnose", "hint", *ENGINE_KINDS)
#: Kinds whose hooks return keys of the result.
PAYLOAD_KINDS = ("study", "post_solve", "after_solve")


#: Studies that solve again without the run's own constraints, so a module's yearly limit would be left out there: option key -> its name.
STUDIES_WITHOUT_RUN_LIMITS = {
    "mgaConfig": "near-optimal alternatives (MGA)", "bidStrategyConfig": "bid-strategy simulation", "assetSwapConfig": "asset swap",
    "merchantConfig": "merchant analysis", "marketSimConfig": "market simulation", "stochasticConfig": "stochastic scenarios",
}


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
    currency: str = "$"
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
    # Ends a run that is only built (backend/pypsa/prepare.py): ``(network, notes, is_problem)``. None = an ordinary run.
    before_solve: Callable[[Any, list[str], bool], None] | None = None
    # Solves another model the way this run is solved: ``(model, scenario, options) -> payload``. The core sets it, so that
    # a module which needs a run of its own during this one does not reach into the pipeline.
    solve_other: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None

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

def hook_modules() -> list[tuple[str, str]]:
    """Every module that ships hooks, as ``(module key, dotted hooks module)``, in key order.

    A module is ``backend/app/<feature>/hooks.py`` (key ``feature``) or ``backend/app/<group>/<feature>/hooks.py``
    (key ``group/feature``); ``hooks`` may also be a package. Found by directory content without importing
    anything, so a group folder is never imported just to look inside it.
    """
    import backend.app as app_pkg

    found: dict[str, str] = {}
    for top in app_pkg.__path__:
        for pkg in pkgutil.iter_modules([top]):
            if not pkg.ispkg:
                continue
            pkg_dir = Path(top) / pkg.name
            children = list(pkgutil.iter_modules([str(pkg_dir)]))
            if any(c.name == "hooks" for c in children):
                found.setdefault(pkg.name, f"{app_pkg.__name__}.{pkg.name}.hooks")
            for sub in children:
                if sub.ispkg and sub.name != "hooks" and any(
                    c.name == "hooks" for c in pkgutil.iter_modules([str(pkg_dir / sub.name)])
                ):
                    found.setdefault(f"{pkg.name}/{sub.name}", f"{app_pkg.__name__}.{pkg.name}.{sub.name}.hooks")
    return sorted(found.items())


def _stray_hooks(keys: set[str]) -> list[str]:
    """``hooks.py`` files under ``backend/app`` that discovery does not load (too deep, or no ``__init__.py``)."""
    import backend.app as app_pkg

    stray: list[str] = []
    for top in app_pkg.__path__:
        root = Path(top)
        for path in sorted([*root.rglob("hooks.py"), *root.rglob("hooks/__init__.py")]):
            if "__pycache__" in path.parts:
                continue
            owner = path.parent if path.name == "hooks.py" else path.parent.parent
            key = owner.relative_to(root).as_posix()
            if key not in keys:
                stray.append(path.relative_to(root).as_posix())
    return stray


def load_modules() -> None:
    """Import the hooks of every module :func:`hook_modules` finds (once, in key order).

    A module whose ``hooks`` fails to import is recorded in :func:`diagnostics` and skipped, so one bad
    module never takes the host down. A ``hooks.py`` that discovery cannot reach (deeper than
    ``<group>/<feature>/``, or in a folder without ``__init__.py``) is logged as a warning and recorded in
    :func:`diagnostics` too, so a moved module never disappears without a word. The scan is by directory
    content, not a hardcoded list.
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
            except Exception as exc:  # noqa: BLE001 - a broken module is reported and skipped
                _log.exception("module %s failed to load its hooks", key)
                _diagnostics.append({"module": key, "error": f"{type(exc).__name__}: {exc}"})
        for rel in _stray_hooks({key for key, _ in found}):
            _log.warning("module hooks %s are not loaded: put them at <feature>/hooks.py or <group>/<feature>/hooks.py", rel)
            _diagnostics.append({"module": rel, "error": "not found by discovery: expected <feature>/hooks.py or "
                                                         "<group>/<feature>/hooks.py, each folder with an __init__.py"})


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


def run_guards(ctx: RunContext) -> None:
    """Run every ``guard`` hook (before the build); a refusal raises ``HTTPException`` from the hook.

    Refuses the run itself when a module did not load: its constraints would be missing from the problem."""
    if broken := diagnostics():
        raise HTTPException(
            status_code=500,
            detail="The run was stopped because a module did not load, and what it adds would be left out: "
                   + "; ".join(f"{d['module']} ({d['error']})" for d in broken),
        )
    for h in hooks("guard"):
        h.fn(ctx)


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
