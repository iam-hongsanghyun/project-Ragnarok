"""The settings of economic retirement (``retirementConfig``). A file of its own: the chain reads them before any network is built."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.app.modules.control_panel import Rule

OPTION_KEY = "retirementConfig"
#: Sheets whose rows can retire.
COMPONENTS = ("generators", "storage_units", "links", "processes")
#: Columns on those sheets: yearly cost that ends with the unit (currency per MW and year), and whether the unit may retire (true / false).
COST_COLUMN = "retirement_fixed_cost"
FLAG_COLUMN = "can_retire"
UNITS = ("selected", "all")


@dataclass(frozen=True)
class Config:
    """The settings of a run.

    Attributes:
        every: every unit of the electric system may retire, except one whose ``can_retire`` is false. Otherwise only those that a rule or
            ``can_retire`` = true names.
        rules: ``{component, column, values}``: the rows of a sheet that have one of the values in a column.
        whole: only whole units retire (``p_nom_mod``, else ``outage_unit_mw``, else the row as one unit).
    """

    enabled: bool = False
    every: bool = False
    rules: tuple[Rule, ...] = ()
    whole: bool = False


def parse(raw: Any) -> Config:
    """``retirementConfig`` as a :class:`Config`; a value that cannot be used is a ``ValueError``."""
    raw = raw if isinstance(raw, dict) else {}
    if not raw.get("enabled"):
        return Config()
    units = raw.get("units") or UNITS[0]
    if units not in UNITS:
        raise ValueError(f"{OPTION_KEY}.units must be one of {', '.join(UNITS)}, got {units!r}.")
    rules = []
    for i, r in enumerate(raw.get("rules") or []):
        at = f"{OPTION_KEY}.rules[{i}]"
        if not isinstance(r, dict) or r.get("component") not in COMPONENTS:
            raise ValueError(f"{at}.component must be one of {', '.join(COMPONENTS)}, got {r.get('component') if isinstance(r, dict) else r!r}.")
        values = tuple(str(v).strip() for v in r.get("values") or [] if str(v).strip())
        if not str(r.get("column") or "").strip() or not values:
            raise ValueError(f"{at} needs a column and at least one value.")
        rules.append(Rule(id=at, component=r["component"], attributes=(), column=str(r["column"]).strip(), values=values))
    return Config(True, units == "all", tuple(rules), bool(raw.get("wholeUnits")))


def is_on(options: dict[str, Any] | None) -> bool:
    """Whether the run's options switch retirement on."""
    raw = (options or {}).get(OPTION_KEY)
    return isinstance(raw, dict) and bool(raw.get("enabled"))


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
