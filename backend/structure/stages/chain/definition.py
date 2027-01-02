"""What a chain run is made of: its stages, what passes between them and how (docs/optimisation-chain.md §3.3).

A definition is data::

    {"version": 1,
     "stages": [{"id": "lt", "kind": "invest"}, {"id": "pasa", "kind": "adequacy"}, {"id": "mt", "kind": "dispatch"},
                {"id": "st", "kind": "rolling", "settings": {"window": "month", "lookaheadDays": 3}}],
     "links": [{"from": "lt", "to": "pasa", "quantity": "capacities"}, {"from": "lt", "to": "mt", "quantity": "capacities"},
               {"from": "lt", "to": "st", "quantity": "capacities"},
               {"from": "pasa", "to": "mt", "quantity": "maintenance"}, {"from": "pasa", "to": "st", "quantity": "maintenance"},
               {"from": "mt", "to": "st", "quantity": "yearly_limits", "method": "target", "band": 0.25}]}

Two stages are optional. ``invest`` (LT) chooses the capacities that the model leaves free; ``adequacy`` (PASA) gives dates to the
maintenance that has none. Every later stage gets what they decide, as fixed values, so their links are filled in when they are left out.

The order of ``stages`` is the order they run in. The runner knows one order (:data:`ORDER`), so another one is refused, and so is a second
stage of a kind.

It is a project setting (``ragnarok:chain:definition``). A stage may state its own value of any chain setting it uses (:data:`GROUPS`); it
goes over the project's setting, and a setting left out is the project's. The windows of ST left out are the project's rolling settings; a link
without method or band leaves them to the plan and the chain settings. No link = that quantity does not pass.
"""
from __future__ import annotations

import json
import math
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use
from backend.structure.stages.chain import settings as chain_settings
from backend.structure.stages.chain.settings import BY_KEY, SPECS, Spec

LIMIT = use("engine.LIMIT")
METHODS = use("engine.METHODS")
STORAGE = use("engine.plan_paths_STORAGE")
required_inputs = use("required_inputs.package")

STATE_KEY = "ragnarok:chain:definition"
VERSION = 1
QUANTITIES = (LIMIT, STORAGE)
#: Stage kinds in the order they run.
ORDER = ("invest", "adequacy", "dispatch", "rolling")
LABELS = {"invest": "LT", "adequacy": "PASA", "dispatch": "MT", "rolling": "ST"}
#: What an optional stage gives to every stage after it, always as fixed values.
FIXED = {"capacities": "invest", "maintenance": "adequacy"}
WINDOWS = ("hours", "month")
#: The windows of ST. ``field``: of the run option ``rollingConfig``.
WINDOW_SPECS = (
    Spec("window", "window", "", "Windows", "hours: windows of a fixed length. month: one window per calendar month.", choices=WINDOWS, group="window"),
    Spec("windowHours", "horizonHours", "h", "Window length", "Time that one window decides.", group="window"),
    Spec("overlapHours", "overlapHours", "h", "Look-ahead", "Time after the window that is solved with it and then solved again.", group="window"),
    Spec("lookaheadDays", "lookaheadDays", "days", "Look-ahead of a month", "Days after the month that are solved with it and then solved again.", group="window"),
)
#: setting of the ST stage -> field of ``rollingConfig``
ROLLING_FIELDS = {s.key: s.field for s in WINDOW_SPECS}
#: Groups of chain settings that a stage may state for itself.
GROUPS = {"invest": ("lt",), "adequacy": ("pasa", "network", "loop"), "dispatch": ("mt", "water", "sddp"), "rolling": ("outages",)}
#: What the screen asks only when another setting of the same stage has this value.
ONLY_WITH = {
    "windowHours": ("window", "hours"), "overlapHours": ("window", "hours"), "lookaheadDays": ("window", "month"),
    **dict.fromkeys(("outageSamples", "outagePick", "outageSeed"), ("outages", "samples")),
    **{s.key: ("inflowScenarios", "sddp") for s in SPECS if s.group == "sddp"},
    "pasaRegionColumn": ("pasaNetwork", "column"), "pasaRegions": ("pasaNetwork", "auto"),
    **dict.fromkeys(("loleTarget", "maxRounds", "toleranceMw", "tolerancePct", "creditSteps"), ("adequacyLoop", "on")),
}
MEANINGS = {
    "invest": "Chooses the capacities that are extendable, on coarse time steps. Every later stage keeps them fixed.",
    "adequacy": "Gives dates to maintenance that has none. It can also measure reliability and make LT build more.",
    "dispatch": "Solves the whole run window once on coarse time steps and makes the plans, with prices.",
    "rolling": "Solves the run window in windows, one after the other, and follows the plans.",
}
QUANTITY_LABELS = {"capacities": "Capacities", "maintenance": "Maintenance dates", LIMIT: "Yearly limit", STORAGE: "Storage level"}
#: Links of the design that the runner does not know, and what does the same today.
NOT_BUILT = {
    "outages": "Forced outages are the setting outages of the ST stage.", "firm_capacity": "LT builds to a target with the setting adequacyLoop of the PASA stage.",
    "storage_start": "ST starts from the storage level of the model.",
}


def stage_specs(kind: str) -> tuple[Spec, ...]:
    """Every setting a stage of this kind may state."""
    own = tuple(s for s in SPECS if s.group in GROUPS[kind])
    return (*WINDOW_SPECS, *own) if kind == "rolling" else own


def own_settings(definition: dict[str, Any]) -> dict[str, Any]:
    """The chain settings that the stages state for themselves."""
    return {k: v for s in definition["stages"] for k, v in (s.get("settings") or {}).items() if k in BY_KEY}


def with_settings(definition: dict[str, Any], used: dict[str, Any]) -> dict[str, Any]:
    """The definition with the values a run used in the place of those its stages state."""
    return {**definition, "stages": [
        {**s, "settings": {k: used.get(k, v) if k in BY_KEY else v for k, v in s["settings"].items()}} if s.get("settings") else s for s in definition["stages"]
    ]}


def standard() -> dict[str, Any]:
    """LT, PASA, MT, ST with both quantities, every setting the project's own. LT does nothing when every capacity is fixed, PASA when no maintenance
    waits for dates."""
    stages = [{"id": "lt", "kind": "invest"}, {"id": "pasa", "kind": "adequacy"}, {"id": "mt", "kind": "dispatch"}, {"id": "st", "kind": "rolling", "settings": {}}]
    return {"version": VERSION, "stages": stages, "links": [*_fixed_links(stages), *({"from": "mt", "to": "st", "quantity": q} for q in QUANTITIES)]}


def _fixed_links(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The links of the optional stages; ``stages`` in the order they run."""
    return [
        {"from": stage["id"], "to": later["id"], "quantity": quantity}
        for quantity, kind in FIXED.items() for i, stage in enumerate(stages) if stage["kind"] == kind for later in stages[i + 1:]
    ]


def plan_links(definition: dict[str, Any]) -> list[dict[str, Any]]:
    """The links from MT to ST."""
    return [link for link in definition["links"] if link["quantity"] in QUANTITIES]


def has(definition: dict[str, Any], kind: str) -> bool:
    return any(s["kind"] == kind for s in definition["stages"])


def _bad(detail: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Chain definition: {detail}")


def _number(key: str, raw: Any, low: float, high: float = math.inf) -> float:
    try:
        value = math.nan if isinstance(raw, bool) else float(raw)
    except (TypeError, ValueError):
        value = math.nan
    if not (math.isfinite(value) and low <= value < high):
        raise ValueError(f"{key} must be a number >= {low:g}" + ("" if math.isinf(high) else f" and < {high:g}") + f", got {raw!r}.")
    return value


def _given(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None and v != ""}


def _setting(kind: str, key: str, raw: Any) -> Any:
    """One setting of a stage, checked; a ``ValueError`` says what is wrong."""
    known = [s.key for s in stage_specs(kind)]
    if key in chain_settings.REMOVED:
        raise ValueError(f"the setting {key} is gone: {chain_settings.REMOVED[key]}.")
    if key not in known:
        raise ValueError(f"unknown setting {key}. Known: {', '.join(known)}.")
    if key in BY_KEY:
        try:
            return chain_settings.clean({key: raw})[key]
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from None
    if key == "window":
        if raw not in WINDOWS:
            raise ValueError(f"window must be one of {', '.join(WINDOWS)}, got {raw!r}.")
        return raw
    value = _number(key, raw, 0.0)
    if key == "windowHours" and value == 0.0:
        raise ValueError("windowHours must be above 0.")
    return value


def examine(raw: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """``(definition, [])`` with blanks dropped, or ``(None, problems)`` when a run could not do it.

    A problem is ``{"stage": id or None, "link": {"from", "to", "quantity"} or None, "message"}``; both ``None`` = the chain as a whole.
    """
    problems: list[dict[str, Any]] = []

    def problem(message: str, stage: str | None = None, link: dict[str, Any] | None = None) -> None:
        where = f"stage {stage}: " if stage else f"link {link.get('quantity')}: " if link is not None else ""
        problems.append({"stage": stage, "link": link and {k: link.get(k) for k in ("from", "to", "quantity")}, "message": where + message})

    if not isinstance(raw, dict) or raw.get("version", VERSION) != VERSION or not all(isinstance(raw.get(k), list) for k in ("stages", "links")):
        problem(f"needs version {VERSION}, stages and links.")
        return None, problems
    for said in use("required_inputs.unknown_names_in")("chainRun", raw):
        problem(said)
    if raw.get("loops"):
        problem(f"loops are not built. {NOT_BUILT['firm_capacity']}")

    ids: set[str] = set()
    stages: list[dict[str, Any]] = []  # the first of each kind
    order = ", ".join(LABELS[k] for k in ORDER)
    for s in raw["stages"]:
        name = str(s.get("id") or "").strip() if isinstance(s, dict) else ""
        if not name or name in ids:
            problem("every stage needs its own id.", name or None)
            continue
        ids.add(name)
        kind = s.get("kind")
        if kind not in ORDER:
            problem(f"kind must be {', '.join(f'{k} ({v})' for k, v in LABELS.items())}, got {kind!r}. No other kind is built.", name)
            continue
        if any(x["kind"] == kind for x in stages):
            problem(f"a second {LABELS[kind]} stage is not built. A chain has one MT and one ST stage, and at most one invest (LT) and one adequacy stage (PASA).", name)
            continue
        late = [LABELS[x["kind"]] for x in stages if ORDER.index(x["kind"]) > ORDER.index(kind)]
        if late:
            problem(f"{LABELS[kind]} cannot run after {' and '.join(late)}. Stages run in the order {order}; LT and PASA can be left out, but no stage can be moved.", name)
        stage, stated = {"id": name, "kind": kind}, s.get("settings") or {}
        settings: dict[str, Any] = {}
        if isinstance(stated, dict):
            for key, value in _given(stated).items():
                try:
                    settings[key] = _setting(kind, key, value)
                except ValueError as exc:
                    problem(str(exc), name)
        else:
            problem("settings must be an object {setting: value}.", name)
        if {"windowHours", "overlapHours"} <= settings.keys() and settings["overlapHours"] >= settings["windowHours"]:
            problem(f"the overlap ({settings['overlapHours']:g} h) must be shorter than the window ({settings['windowHours']:g} h).", name)
        if settings or kind == "rolling":
            stage["settings"] = settings
        stages.append(stage)
    by_kind = {s["kind"]: s["id"] for s in stages}
    if not {"dispatch", "rolling"} <= by_kind.keys():
        problem("needs one dispatch stage (MT) and one rolling stage (ST).")
    for stage in stages:
        if stage.get("settings", {}).get("adequacyLoop") == "on" and "invest" not in by_kind:
            problem("building to a reliability target (adequacyLoop) needs an LT stage, which builds more.", stage["id"])

    ordered = sorted(stages, key=lambda s: ORDER.index(s["kind"]))
    fixed = _fixed_links(ordered)
    links: list[dict[str, Any]] = []
    for item in raw["links"]:
        link = _given(item) if isinstance(item, dict) else {}
        quantity = link.get("quantity")
        if not isinstance(quantity, str):
            problem("needs from, to and quantity.", link=link)
        elif quantity in FIXED:
            source = FIXED[quantity]
            if {k: link.get(k) for k in ("from", "to", "quantity")} not in fixed:
                problem(f"must go from the {source} stage ({LABELS[source]}) to a later one.", link=link)
            elif link.get("method", "fixed") != "fixed":
                problem(f"passes as it is (method fixed), got {link['method']!r}.", link=link)
        elif quantity not in QUANTITIES:
            problem(f"an MT stage produces {' and '.join(QUANTITIES)}." + (f" {NOT_BUILT[quantity]}" if quantity in NOT_BUILT else ""), link=link)
        elif (link.get("from"), link.get("to")) != (by_kind.get("dispatch"), by_kind.get("rolling")):
            problem(f"must go from {by_kind.get('dispatch', 'an MT stage')} to {by_kind.get('rolling', 'an ST stage')}.", link=link)
        elif any(x["quantity"] == quantity for x in links):
            problem("stated twice. Keep one.", link=link)
        else:
            if link.get("method", METHODS[0]) not in METHODS:
                problem(f"method must be one of {', '.join(METHODS)}, got {link['method']!r}.", link=link)
            if "band" in link:
                try:
                    link["band"] = _number("band", link["band"], 0.0, 1.0)
                except ValueError as exc:
                    problem(str(exc), link=link)
            links.append({k: link[k] for k in ("from", "to", "quantity", "method", "band") if k in link})
    if not links:
        problem("nothing passes from MT to ST. Add a link, or run a plain rolling run.")
    return (None, problems) if problems else ({"version": VERSION, "stages": ordered, "links": fixed + links}, [])


def check(raw: Any) -> dict[str, Any]:
    """The definition with blanks dropped; anything a run could not do is a 400 that names the stage or link."""
    definition, problems = examine(raw)
    if definition is None:
        raise _bad(" ".join(p["message"] for p in problems))
    return definition


def tables(values: dict[str, Any], *, settings: bool) -> dict[str, Any]:
    """What a chain can be made of, for the screen and MCP. ``values``: the project's chain settings. ``settings``: describe each
    setting of a stage, not only its key."""
    def described(kind: str) -> list[Any]:
        specs = stage_specs(kind)
        if not settings:
            return [s.key for s in specs]
        return [{**chain_settings.row(s, values), "onlyWith": ONLY_WITH.get(s.key)} for s in specs]

    return {
        "kinds": [{"kind": k, "label": LABELS[k], "meaning": MEANINGS[k], "settings": described(k)} for k in ORDER],
        "links": [
            *({"quantity": q, "label": QUANTITY_LABELS[q], "from": k, "to": list(ORDER[ORDER.index(k) + 1:]), "methods": ["fixed"], "automatic": True} for q, k in FIXED.items()),
            *({"quantity": q, "label": QUANTITY_LABELS[q], "from": "dispatch", "to": ["rolling"], "methods": list(METHODS), "automatic": False} for q in QUANTITIES),
        ],
    }


def written(state: dict[str, str] | None) -> Any:
    """The project's definition as it is, also one that cannot run yet; without one, the standard one."""
    raw = (state or {}).get(STATE_KEY)
    if not raw:
        return standard()
    try:
        return json.loads(raw)
    except ValueError:
        raise _bad(f"project setting {STATE_KEY} is not valid JSON.") from None


def stored(state: dict[str, str] | None) -> dict[str, Any]:
    """The project's definition, or the standard one; a 400 when it cannot run."""
    return check(written(state))


def about(definition: dict[str, Any], rolling: dict[str, Any], band: float, method: str) -> str:
    """The ST stage in one line, to tell runs of one chain apart. ``band`` / ``method``: the settings a link may leave to."""
    if str(rolling.get("window") or "").lower() == "month":
        windows = f"month windows, {float(rolling.get('lookaheadDays') or 0.0):g} d look-ahead"
    elif rolling.get("horizonHours") not in (None, ""):
        windows = f"{float(rolling['horizonHours']):g} h windows, {float(rolling.get('overlapHours') or 0.0):g} h look-ahead"
    else:
        windows = f"windows of {rolling.get('horizonSnapshots') or 'an unstated number of'} snapshots, {rolling.get('overlapSnapshots') or 0} look-ahead"
    how = []
    for link in plan_links(definition):
        used = link.get("method", method)
        how.append(link["quantity"].replace("_", " ") + f": {used}" + (f" {link.get('band', band):g}" if used == "target" else ""))
    return "; ".join([windows, *how])


def rolling_config(definition: dict[str, Any], project: dict[str, Any] | None) -> dict[str, Any]:
    """``rollingConfig`` of the ST stage: its own settings over the run's. A 400 that names the window or the overlap when neither states it."""
    (name,) = (s["id"] for s in definition["stages"] if s["kind"] == "rolling")
    (settings,) = ({k: v for k, v in s["settings"].items() if k in ROLLING_FIELDS} for s in definition["stages"] if s["kind"] == "rolling")
    out = {**(project or {}), **{ROLLING_FIELDS[k]: v for k, v in settings.items()}, "enabled": True}
    blank = [
        f"{i.what} is not given. Enter it on the chain page in the settings of this stage ({key}), or for the project in {i.where}."
        for key in ("windowHours", "overlapHours") if not (i := required_inputs.input_of("rollingConfig", ROLLING_FIELDS[key])).given(out)
    ] if str(out.get("window") or "hours").strip().lower() != "month" else []
    if blank:
        raise _bad(f"stage {name}: {' '.join(blank)}")
    if "windowHours" in settings or "overlapHours" in settings:
        if out.get("horizonHours") in (None, ""):
            raise _bad(f"stage {name}: state windowHours too, the project's rolling settings are in snapshots.")
        if float(out.get("overlapHours") or 0.0) >= float(out["horizonHours"]):
            raise _bad(f"stage {name}: the overlap ({float(out['overlapHours']):g} h) must be shorter than the window ({float(out['horizonHours']):g} h).")
    return out
