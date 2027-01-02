"""The modules of Flow: every function of the program that takes something in, as the register of the modules has it.

Nothing is listed here. A function that is added is a module as soon as it states its inputs (``docs/module-register.md``), and one whose folder is gone is none.
What only the function itself can say stands in its ``Inputs``: which rows of a shared sheet are its own (``own_rows``), and where a setting is kept that is no
run setting (``kept_at``).
"""
from __future__ import annotations

import copy
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend import experimental, module_register
from backend.app.hook_registry.table import use

from .schema import FlowValidationError

mh = use("hook_registry.module_hooks")
statements = use("hook_registry.statements")
run_choices = use("scenarios.run_choices")
run_settings = use("scenarios.run_settings")

#: This function. A case of a Flow cannot hold the Flow that it is in, so it is no module of itself.
OWN = "run/flow"
#: The currency is one for the whole project, so no case has its own.
NOT_IN_A_CASE = ("currencyCode", "currencySymbol")
GRID = run_choices.GRID
#: What a solve box can start: the runs of the queue and the chain of stages. Companies and a Flow have a start of their own.
_SOLVABLE = ("queue", "chain")


@dataclass(frozen=True)
class Module:
    """One function as Flow sees it."""

    module_id: str
    label: str
    place: tuple[str, ...]
    experimental: bool
    #: Its own sheets and series: *Show all* and *Keep the values of now* take them whole.
    sheets: tuple[str, ...]
    #: Shared sheet -> the columns there that are its own.
    columns: dict[str, tuple[str, ...]]
    #: Series of shared sheets that are its own.
    series: tuple[str, ...]
    #: Shared sheet -> which whole rows are its own, in words.
    row_words: dict[str, str]
    settings: tuple[str, ...]
    #: The name of its box: the label, with the part of the menu before it where several functions are called the same.
    title: str
    #: The names of its pages.
    pages: tuple[str, ...]
    #: What its own pages solve: the run choices of its kind ``what``, without the grid.
    solves: tuple[str, ...]
    #: Where the function says which these rows are.
    own_rows: tuple[Callable[[dict[str, Any]], dict[str, set[str]]], ...] = field(default=(), compare=False)

    def rows(self, model: dict[str, Any]) -> dict[str, set[str]]:
        """Sheet -> the names of the rows that are its own: those that the function names, else every row of the sheet."""
        out: dict[str, set[str]] = {}
        for stated in self.own_rows:
            for sheet, names in stated(model).items():
                out[sheet] = out.get(sheet, set()) | names
        for sheet in self.row_words.keys() - out.keys():
            out[sheet] = {module_register.cell_text(r.get("name")) for r in model.get(sheet) or []}
        return out


def _unique(names: Any) -> tuple[str, ...]:
    return tuple(dict.fromkeys(names))


def _own_rows(function: dict[str, Any]) -> tuple[Callable[[dict[str, Any]], dict[str, set[str]]], ...]:
    pages = {item["id"] for item in function["items"]}
    return tuple(s.own_rows for s in statements.inputs() if s.own_rows and s.item in pages and s.function in ("", function["id"]))


def _module(function: dict[str, Any], sheets: dict[str, Any], solvable: set[str], readable: frozenset[str], labels: list[str]) -> Module | None:
    taken = [item["inputs"] for item in function["items"] if item["inputs"]]
    own = _unique(s for i in taken for s in i.get("sheets", ()) if not sheets[s].get("record"))
    columns: dict[str, tuple[str, ...]] = {}
    for i in taken:
        for sheet, names in i.get("columns", {}).items():
            columns[sheet] = _unique([*columns.get(sheet, ()), *names])
    words = {sheet: said for i in taken for sheet, said in i.get("rows", {}).items()}
    settings = _unique(s for i in taken for s in i.get("settings", ()) if s in readable and s not in NOT_IN_A_CASE)
    series = _unique(s for i in taken for s in i.get("series", ()))
    if not (own or columns or words or settings or series):
        return None
    title = function["label"] if labels.count(function["label"]) == 1 else " > ".join(function["place"][-2:])
    return Module(function["id"], function["label"], tuple(function["place"]), function["experimental"], own, columns, series, words, settings, title, _unique(item["label"] for item in function["items"]),
                  _unique(s["id"] for item in function["items"] for s in item["solves"] if s["group"] == run_choices.WHAT and s["id"] in solvable and s["id"] != GRID),
                  _own_rows(function))


def _modules(register: dict[str, Any]) -> dict[str, Module]:
    solvable = {r.choice_id for r in run_choices.registered() if r.way in _SOLVABLE}
    readable, labels = known_settings(), [f["label"] for f in register["functions"]]
    found = (_module(f, register["sheets"], solvable, readable, labels) for f in register["functions"] if f["id"] != OWN)
    return {m.module_id: m for m in found if m}


def registered() -> dict[str, Module]:
    """Every module by its id, in the order of the menus."""
    return _modules(module_register.load())


def visible(state: dict[str, str] | None) -> dict[str, Module]:
    """Those that the project can use: with its switch off, without the experimental functions and pages."""
    return _modules(module_register.shown(experimental.switch_is_on(state)))


def words_of(module: Module) -> str:
    """What a search looks through: the place in the menus with the name, and the pages."""
    return " ".join([*module.place, module.label, *module.pages]).lower()


def matches(words: str, search: str) -> bool:
    """Whether every word that was typed is in there, also as a part of a word. The screen does the same (``logic/adding.ts``)."""
    return all(part in words for part in search.lower().replace(">", " ").split())


def _off(what: str) -> FlowValidationError:
    return FlowValidationError(f"{what} is an experimental function, and they are off in this project. Turn on Settings > Project defaults > Experimental functions to use it.")


def named(module_id: str, state: dict[str, str] | None) -> Module:
    """Raises:
        FlowValidationError: there is no such module, or it is experimental and the switch of the project is off.
    """
    if module_id == OWN:
        raise FlowValidationError("A Flow cannot hold itself as a module. Its assumptions are edited in Run > Flow.")
    seen = visible(state)
    if module_id in seen:
        return seen[module_id]
    if module_id in (known := registered()):
        raise _off(known[module_id].label)
    raise FlowValidationError(f"There is no module {module_id!r} that Flow can use. A module is a function that takes something in: {', '.join(seen)}.")


def refuse_hidden(sheets: set[str], settings: set[str], state: dict[str, str] | None) -> None:
    """Refuse a sheet or a setting that only experimental functions have, while the switch of the project is off."""
    if experimental.switch_is_on(state):
        return
    whole, seen = module_register.load(), module_register.shown(False)
    hidden = (set(whole["sheets"]) - set(seen["sheets"])) | (module_register.settings(whole) - module_register.settings(seen))
    if used := sorted((sheets | settings) & hidden):
        raise _off(f"What takes in {', '.join(used)}")


# ── what a solve box solves ──────────────────────────────────────────────────

def solve_choices(state: dict[str, str] | None) -> list[dict[str, str]]:
    """What a solve box can solve: the list of the Run box, without what has a start of its own."""
    shown = module_register.shown(experimental.switch_is_on(state))
    ids = {s["id"] for f in shown["functions"] for item in f["items"] for s in item["solves"]}
    return [{"id": r.choice_id, "label": r.label, "hint": r.hint} for r in run_choices.registered() if r.group == run_choices.WHAT and r.way in _SOLVABLE and r.choice_id in ids]


def default_solve(module: Module) -> str:
    """What a new solve box below a module solves, until the user picks something else: what its pages solve, where that is one thing, else the grid."""
    return module.solves[0] if len(module.solves) == 1 else GRID


def solve_named(solves: str, state: dict[str, str] | None) -> str:
    """Raises:
        FlowValidationError: a solve box cannot solve that.
    """
    known = [c["id"] for c in solve_choices(state)]
    if solves not in known:
        raise FlowValidationError(f"A solve box cannot solve {solves!r}. It solves one of: {', '.join(known)}.")
    return solves


# ── settings ─────────────────────────────────────────────────────────────────

def _kept_at() -> dict[str, str]:
    """Settings that are no run setting -> the key of the project's app state that holds them."""
    return {name: key for s in statements.inputs() for name, key in s.kept_at.items()}


def known_settings() -> frozenset[str]:
    """Every setting that a project keeps. An option that only a single run holds is none."""
    return frozenset(s.key for s in run_settings.specs()) | _kept_at().keys()


def read_settings(state: dict[str, str] | None, labels: list[str]) -> dict[str, Any]:
    """Every setting as a saved app state holds it; ``None`` = blank."""
    out = run_settings.read(state, labels)
    for name, key in _kept_at().items():
        try:
            out[name] = json.loads((state or {}).get(key) or "null")
        except ValueError:
            out[name] = None
    return out


def write_settings(state: dict[str, str], values: dict[str, Any], reset: list[str], *, labels: list[str], step_hours: float, check: str = "none") -> dict[str, str]:
    """``state`` with these values; of an object only the fields that are stated. ``check``: as in ``run_settings.apply``.

    Raises:
        HTTPException: a run setting that does not take the value.
    """
    kept = _kept_at()
    out = dict(state)
    for name in [n for n in reset if n in kept]:
        out.pop(kept[name], None)
    for name in [n for n in values if n in kept]:
        there = json.loads(out.get(kept[name]) or "null")
        value = values[name]
        if isinstance(value, dict) and isinstance(there, dict):
            value = {k: v for k, v in {**there, **value}.items() if v is not None}
        out[kept[name]] = json.dumps(value, ensure_ascii=False)
    rest = {k: v for k, v in values.items() if k not in kept}
    left = [n for n in reset if n not in kept]
    return run_settings.apply(out, rest, labels=labels, step_hours=step_hours, reset=left, check=check) if rest or left else out


def options_of_kept(state: dict[str, str], stated: set[str], solves: str) -> dict[str, Any]:
    """The options of a run for the settings that a case states and that are no run setting: a run reads them from the project, so they are named for it here, blank ones too."""
    switches = {r.option: r.choice_id for r in run_choices.registered() if r.option}
    found = read_settings(state, [])
    return {name: copy.deepcopy(found[name]) for name, key in _kept_at().items() if name in stated and name != key and switches.get(name, solves) == solves}
