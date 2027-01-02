"""What a module states about itself, so that no list of the program names it: its run settings and its inputs.

Three hook kinds of :mod:`.module_hooks`, registered like any other, so what a removed module stated is gone with its folder:

``run_setting``
    ``fn() -> [RunSetting]``: the blocks of a run's options that the module owns, each with its defaults, its fields, what it needs and how it solves.
    The presets, the run settings, the reference of the options and the required inputs are made from these statements.
``inputs``
    ``fn() -> [Inputs]``: the sheets of the module and what is its own in shared sheets. The register of modules
    (``scripts/hook_tree/modules.py``) and the lists of series and of sheets with several naming columns are made from them.

``study_index``
    ``fn() -> [Study]``: the results that an agent reads by name (``describe_studies``, ``get_study_result``).

How a module states them: ``docs/module-register.md``.
"""
from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from . import module_hooks as mh

Block = dict[str, Any]


def with_lists(*fields: str) -> Callable[[Block], Block]:
    """A clone for a block whose ``fields`` are always lists, also where the stored block has none."""
    def clone(block: Block) -> Block:
        return {**copy.deepcopy(block), **{name: list(block.get(name) or []) for name in fields}}

    return clone


@dataclass(frozen=True, eq=False)
class RunSetting:
    """One setting of a run that a module owns.

    ``stored`` says where the project keeps it: ``scenario`` (a block of the live scenario), ``advanced`` (the Solver page), or ``""`` for a block that
    only a run's options hold.
    """

    key: str
    #: The page that shows it (an item id of a ``menu.tsx``), which also says which function it belongs to.
    item: str
    label: str = ""
    stored: str = "scenario"
    #: The value of a new project.
    default: Callable[[], Any] = dict
    #: A copy that shares nothing with what it is made of.
    clone: Callable[[Block], Block] = copy.deepcopy
    #: The description in the table of the run settings, with the kind and the unit there.
    text: str = ""
    kind: str = "object"
    unit: str = ""

    # the reference of the run options
    meaning: str = ""
    reader: str = ""
    #: field -> (type, unit, meaning[, allowed]); a dot leads into a block, ``[]`` marks the items of a list.
    fields: Mapping[str, tuple[Any, ...]] = field(default_factory=dict)
    #: field -> ``least`` / ``above`` / ``most``: outside it the reader could not use the number as stated.
    bounds: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    #: Fields that have no default and are not needed.
    optional: tuple[str, ...] = ()
    #: Fields the screen sends and the server does not read.
    unread: tuple[str, ...] = ()
    #: Fields with a choice of words whose reader takes them in capitals too.
    any_case: tuple[str, ...] = ()
    #: Further rows of the reference: what the server accepts and the screen never sends, as the arguments of ``RunOption``.
    beside: tuple[Mapping[str, Any], ...] = ()

    # what a run needs of it (backend/app/required_inputs)
    required: tuple[Any, ...] = ()
    #: field -> (what the number must be, in words, and as a test).
    limits: Mapping[str, tuple[str, Callable[[float], bool]]] = field(default_factory=dict)
    #: (lower, upper): fields that are the two ends of a range.
    ends: tuple[tuple[str, str], ...] = ()
    #: Fields that every run reads, also while the block is off.
    always_read: tuple[str, ...] = ()

    # an ``advanced`` one
    #: The fields a stated object may have, and what it takes for those it leaves out.
    keys: tuple[str, ...] = ()
    partly: Mapping[str, Any] = field(default_factory=dict)
    #: The stored value as the option of a run; ``None`` = the run gets none.
    as_option: Callable[[Any], Any] = lambda value: value or None

    # how a run with it solves
    #: It solves the model again without the run's own constraints, so a yearly limit of another module is left out there.
    solves_again: bool = False
    #: It solves something else than the window of the model once.
    other_problem: bool = False
    #: It solves several problems one after another, or none, so there is no single problem to write to a file.
    not_one_problem: bool = False
    #: It solves the window in parts.
    in_parts: bool = False
    #: A study of the finished result.
    after_solve: bool = False
    #: It changes how a run solves or what it solves after, and nothing of the network that is built: a stored run is read without it.
    not_built: bool = False


@dataclass(frozen=True, eq=False)
class Inputs:
    """What one page of a module takes in, each fact stated by the module and nowhere else."""

    #: The page where a user enters it (an item id of a ``menu.tsx``), which also says which function it belongs to.
    item: str
    #: The id of the function, where several functions show a page of that name.
    function: str = ""
    #: Its own sheets -> the columns that together name a row.
    sheets: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: Of these, the ones whose rows belong to a component, named in ``component`` and ``name``: they are renamed and removed with it.
    with_component: tuple[str, ...] = ()
    #: Its own sheets with one row for each snapshot and one column for each name.
    series: tuple[str, ...] = ()
    #: What the columns of such a series are called after, where it is the name of a component: sheet -> component sheet.
    series_of: Mapping[str, str] = field(default_factory=dict)
    #: Sheets that it shares -> the columns there that it reads or writes as its own.
    columns: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: Series of shared sheets that are its own, such as ``generators-p_max_pu``.
    shared_series: tuple[str, ...] = ()
    #: Sheets that it shares and in which whole rows are its own -> which ones, in words.
    rows: Mapping[str, str] = field(default_factory=dict)
    #: ``fn(model) -> sheet -> names``: these rows. Without it nothing can tell them from the others, and the sheet is taken whole.
    own_rows: Callable[[dict[str, Any]], dict[str, set[str]]] | None = None
    #: Own sheets in which the user may leave a naming column blank -> ``fn(rows) -> rows`` with the names filled in.
    names: Mapping[str, Callable[[list[dict[str, Any]]], list[dict[str, Any]]]] = field(default_factory=dict)
    #: Options of a run that it owns and that are no :class:`RunSetting`.
    settings: tuple[str, ...] = ()
    #: Of these, the ones that the project keeps and that are no run setting -> the key of its app state. One without a key is an option of a single run.
    kept_at: Mapping[str, str] = field(default_factory=dict)
    #: Own sheets that hold what the program wrote and no input.
    records: tuple[str, ...] = ()
    #: Own sheets that the screen writes with defaults when it opens a project without them.
    made_by_screen: tuple[str, ...] = ()
    #: Block of its results with a flat list of rows -> the sheet it gets in a workbook.
    result_tables: Mapping[str, str] = field(default_factory=dict)
    #: Its limits in Settings > Limits: key -> (label, unit, meaning).
    limits: Mapping[str, tuple[str, str, str]] = field(default_factory=dict)
    #: Its numbers in Settings > Calculation: setting -> :class:`backend.app.project_settings.module_configs.Numbers`.
    numbers: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Study:
    """A result of a run that is read by its name."""

    study_id: str
    title: str
    #: The blocks of the result that it writes.
    results: tuple[str, ...]
    #: How a run gets it, in words.
    enable: str
    #: The option of a run that switches it on; empty = it follows from the inputs, or every run has it.
    option: str = ""
    #: Id of its ``study`` or ``post_solve`` hook: "" = the same as ``study_id``, ``None`` = the run itself writes it.
    hook: str | None = ""


@lru_cache(maxsize=8)
def _settings(registered: tuple[mh.Hook, ...]) -> dict[str, RunSetting]:
    out: dict[str, RunSetting] = {}
    for hook in registered:
        for setting in hook.fn():
            if setting.key in out:
                raise mh.HookConflict(f"run setting {setting.key!r} is stated twice, again by {hook.module!r}")
            out[setting.key] = setting
    return out


def run_settings() -> dict[str, RunSetting]:
    """Every run setting that a module states, by its key, in the order of the hooks."""
    return _settings(tuple(mh.hooks("run_setting")))


def blocks() -> dict[str, RunSetting]:
    """Those that are a block of the live scenario."""
    return {k: s for k, s in run_settings().items() if s.stored == "scenario"}


def label_of(key: str) -> str:
    """The name of a setting in a message: its own, or the key when the module is gone."""
    found = run_settings().get(key)
    return found.label or key if found else key


def labels(flag: str) -> dict[str, str]:
    """``{key: label}`` of the settings with ``flag`` (a yes / no field of :class:`RunSetting`)."""
    return {k: s.label or k for k, s in run_settings().items() if getattr(s, flag)}


def with_field(*names: str) -> tuple[str, ...]:
    """The settings whose blocks have all these fields."""
    return tuple(k for k, s in run_settings().items() if all(name in s.fields for name in names))


@lru_cache(maxsize=8)
def _stated(registered: tuple[mh.Hook, ...]) -> tuple[Inputs, ...]:
    return tuple(stated for hook in registered for stated in hook.fn())


def inputs() -> tuple[Inputs, ...]:
    """What every module states of its sheets."""
    return _stated(tuple(mh.hooks("inputs")))


def series_sheets() -> frozenset[str]:
    """The sheets of modules that are read as a series although their name has no dash."""
    return frozenset(s for stated in inputs() for s in stated.series)


def series_of() -> dict[str, str]:
    """Series sheet of a module -> the component sheet whose names its columns are."""
    return {k: v for stated in inputs() for k, v in stated.series_of.items()}


def keyed_by_component() -> dict[str, tuple[str, ...]]:
    """The sheets whose rows belong to a component and are named by more than it: ``(component, name, attribute)``."""
    return {s: stated.sheets[s] for stated in inputs() for s in stated.with_component}


def names_filled() -> dict[str, Callable[[list[dict[str, Any]]], list[dict[str, Any]]]]:
    """Sheet -> what fills in the names of its rows that the user left blank."""
    return {k: v for stated in inputs() for k, v in stated.names.items()}


def made_by_screen() -> tuple[str, ...]:
    """The sheets that the screen writes with defaults when it opens a project without them."""
    return tuple(s for stated in inputs() for s in stated.made_by_screen)


def result_tables() -> dict[str, str]:
    """Block of a result -> the sheet of its ``table`` in a workbook."""
    return {k: v for stated in inputs() for k, v in stated.result_tables.items()}


def module_limits() -> dict[str, tuple[str, str, str]]:
    """The limits that belong to a module: key -> (label, unit, meaning)."""
    return {k: v for stated in inputs() for k, v in stated.limits.items()}


def module_numbers() -> dict[str, list[Any]]:
    """Setting of numbers -> what each module has in it."""
    out: dict[str, list[Any]] = {}
    for stated in inputs():
        for key, numbers in stated.numbers.items():
            out.setdefault(key, []).append(numbers)
    return out


def studies() -> dict[str, Study]:
    """Every result that a module states, by its id, in the order of the hooks.

    Raises:
        HookConflict: an id is stated twice.
    """
    out: dict[str, Study] = {}
    for hook in mh.hooks("study_index"):
        for study in hook.fn():
            if study.study_id in out:
                raise mh.HookConflict(f"study {study.study_id!r} is stated twice, again by {hook.module!r}")
            out[study.study_id] = study
    return out
