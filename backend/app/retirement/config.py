"""The settings of economic retirement (``retirementConfig``). A file of its own: the chain reads them before any network is built.

``enabled``, ``units``, ``rules`` and ``wholeUnits`` hold for every part (generation, renewables, storage). ``parts`` may state a value of its own for one
part, ``{generation: {units: "all"}}``; what a part does not state it reads from the common values, so a project without ``parts`` runs as it always did.
Rules of a part are added to the common ones and select among its own assets.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from backend.app.selectors.rows import RowRule

from .fixed_cost import COST_COLUMN  # noqa: F401 - the columns of this feature are read from here
from .rule import FLAG_COLUMN  # noqa: F401

OPTION_KEY = "retirementConfig"
PARTS_KEY = "parts"
#: Sheets whose rows can retire.
COMPONENTS = ("generators", "storage_units", "links", "processes")
UNITS = ("selected", "all")


@dataclass(frozen=True)
class Config:
    """The settings of a run, or of one part (:meth:`of`).

    Attributes:
        every: every unit of the electric system may retire, except one whose ``can_retire`` is false. Otherwise only those that a rule or
            ``can_retire`` = true names.
        rules: ``{component, column, values}``: the rows of a sheet that have one of the values in a column.
        whole: only whole units retire (``p_nom_mod``, else ``outage_unit_mw``, else the row as one unit).
        own_rules: of a part: the rules stated for it alone.
        parts: the settings of the parts that state something of their own.
    """

    enabled: bool = False
    every: bool = False
    rules: tuple[RowRule, ...] = ()
    whole: bool = False
    own_rules: tuple[RowRule, ...] = ()
    parts: dict[str, Config] = field(default_factory=dict)

    def of(self, part_id: str) -> Config:
        """What holds for a part: its own values, else the common ones."""
        return self.parts.get(part_id) or replace(self, parts={})


def _rules(raw: Any, at: str, components: tuple[str, ...]) -> tuple[RowRule, ...]:
    out = []
    for i, r in enumerate(raw or []):
        here = f"{at}.rules[{i}]"
        if not isinstance(r, dict) or r.get("component") not in components:
            raise ValueError(f"{here}.component must be one of {', '.join(components)}, got {r.get('component') if isinstance(r, dict) else r!r}.")
        values = tuple(str(v).strip() for v in r.get("values") or [] if str(v).strip())
        if not str(r.get("column") or "").strip() or not values:
            raise ValueError(f"{here} needs a column and at least one value.")
        out.append(RowRule(component=r["component"], column=str(r["column"]).strip(), values=values))
    return tuple(out)


def _every(raw: dict[str, Any], at: str) -> bool:
    units = raw.get("units") or UNITS[0]
    if units not in UNITS:
        raise ValueError(f"{at}.units must be one of {', '.join(UNITS)}, got {units!r}.")
    return units == "all"


def _stated(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The parts that state something."""
    given = raw.get(PARTS_KEY)
    return {str(k): v for k, v in given.items() if isinstance(v, dict) and any(x is not None for x in v.values())} if isinstance(given, dict) else {}


def parse(raw: Any) -> Config:
    """``retirementConfig`` as a :class:`Config`; a value that cannot be used is a ``ValueError``."""
    if not is_on({OPTION_KEY: raw}):
        return Config()
    on = bool(raw.get("enabled"))
    common = Config(on, _every(raw, OPTION_KEY), _rules(raw.get("rules"), OPTION_KEY, COMPONENTS), bool(raw.get("wholeUnits")))
    own: dict[str, Config] = {}
    for part_id, given in _stated(raw).items():
        from .parts import get  # the parts register when the modules load

        at, stated = f"{OPTION_KEY}.{PARTS_KEY}.{part_id}", {k: v for k, v in given.items() if v is not None}
        own[part_id] = replace(
            common,
            enabled=bool(stated.get("enabled", common.enabled)), every=_every(stated, at) if "units" in stated else common.every,
            whole=bool(stated.get("wholeUnits", common.whole)), own_rules=_rules(stated.get("rules"), at, get(part_id).components),
        )
    return replace(common, parts=own)


def is_on(options: dict[str, Any] | None) -> bool:
    """Whether the run's options switch retirement on, for all parts or for one."""
    raw = (options or {}).get(OPTION_KEY)
    return isinstance(raw, dict) and (bool(raw.get("enabled")) or any(bool(p.get("enabled")) for p in _stated(raw).values()))


def settled(options: dict[str, Any] | None) -> dict[str, Any] | None:
    """What LT decided, in the ST run of a chain; ``None`` in any other run."""
    chain = (options or {}).get("chainRun")
    found = chain.get("retirement") if isinstance(chain, dict) else None
    return found if isinstance(found, dict) else None


def chooses(options: dict[str, Any] | None) -> bool:
    """Whether this run decides what retires: MT and ST of a chain take the sizes of LT instead."""
    options = options or {}
    stage = options.get("chainStage")
    later = isinstance(stage, dict) and stage.get("kind") == "dispatch"
    return is_on(options) and not options.get("chainRun") and not later
