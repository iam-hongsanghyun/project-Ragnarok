"""What a run can solve, and the conditions it can be solved under: one list for the screen, MCP, Flow and a run that names its choice.

A run solves exactly one thing (``what``). The ways to solve it and the additions (``how``, ``add``) are conditions of that one solve. Several solves in
order are a Flow.

The modules register the rows (hook kind ``run_choice``, :class:`backend.app.hook_registry.module_hooks.RunChoice`), so a module that is gone is not in
the list. No rule stands here. Whether a row can be chosen beside the others is asked of the checks that refuse a run (:func:`.run_modes.refusals`), once
with the row and once without it: what is only refused with it is its reason, in the words of the run.

Algorithm:
    $$ R(x \\mid C) = F(C \\cup \\{x\\}) \\setminus F(C) $$
    ASCII: reasons(x given C) = refusals(C with x) minus refusals(C)

    ``C``: the rows chosen, ``x``: one more row, ``F``: every reason the run with these rows is refused for.

A choice is ``{"solve": id, "with": [ids]}``. Without ``with`` the project keeps its ways and additions; with it, exactly those named are on.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException

from backend import experimental
from backend.app.hook_registry.table import use

from . import presets, run_modes, run_settings

mh = use("hook_registry.module_hooks")
model_store = use("session.model_store")
app_state = use("project_settings.app_state")

#: The option of a run that names its choice. It is resolved at the submission and not kept: the run holds the switches it stands for.
OPTION_KEY = "runChoice"
WHAT, WITH, MODEL = "what", ("how", "add"), "model"
GRID = "grid"
#: The last answer of a way with checks of its own, which read the whole model: choice -> (what it was asked on, its reasons).
_own_checks: dict[str, tuple[str, list[str]]] = {}
#: The answers of the checks of a run for the project they were asked on last: (what it was asked on, choice -> reasons). Each press in the run box asks again.
_last_asked: tuple[str, dict[tuple[str, frozenset[str]], list[str]]] = ("", {})
#: Where a choice is started that is no run of the queue.
_OWN_START = {"companies": "POST /api/market/runs (MCP: start_market_run)", "flow": "POST /api/flow/run (MCP: run_flow)"}
_IN_ORDER = "To solve several in order, make a Flow (Run > Flow)."


def registered() -> list[Any]:
    """Every row of every module, the core first."""
    return [row for hook in mh.hooks("run_choice") for row in hook.fn()]


def _entry(row: Any) -> dict[str, Any] | None:
    if row.entry:
        return next((e for e in experimental.load_experimental_config()["entries"] if e.get("id") == row.entry), None)
    return experimental.entry_for_option(row.option) if row.option else None


def _on(row: Any, options: dict[str, Any]) -> bool:
    return bool(row.option) and experimental.option_is_on(row.option, options.get(row.option))


def _switched(row: Any, options: dict[str, Any], on: bool) -> dict[str, Any]:
    """``options`` with the block of a row on or off. A block that is so already stays as it is, and what else it states is kept."""
    if not row.option or _on(row, options) == on:
        return options
    if row.way == "chain":
        return {**options, row.option: True} if on else {k: v for k, v in options.items() if k != row.option}
    default = presets.config_blocks()[row.option][0]() if row.option in presets.config_blocks() else {}
    block = {**default, **(options.get(row.option) or {}), "enabled": on}
    if row.option == "pathwayConfig":
        block["planningMode"] = "pathway" if on else "single_period"
    if not on and isinstance(block.get("parts"), dict):  # a part may be on while the common switch is off
        block["parts"] = {k: {**p, "enabled": False} if isinstance(p, dict) and p.get("enabled") else p for k, p in block["parts"].items()}
    return {**options, row.option: block}


def _options_of(rows: list[Any], options: dict[str, Any], solve: str, chosen: Iterable[str]) -> dict[str, Any]:
    """The options of a run with exactly these rows on."""
    wanted = {solve, *chosen}
    for row in rows:
        options = _switched(row, options, row.choice_id in wanted)
    return options


def _solves_on(rows: list[Any], options: dict[str, Any]) -> list[Any]:
    """The things to solve that are switched on. The grid has no switch."""
    return [r for r in rows if r.group == WHAT and _on(r, options)]


def _in_order(shown: list[Any]) -> str:
    """The way to solve several, for the end of a reason: nothing where the project does not show Flow."""
    return f" {_IN_ORDER}" if any(r.way == "flow" for r in shown) else ""


def _several(on: list[Any], shown: list[Any]) -> str:
    return f"A run solves one thing, and {' and '.join(r.label for r in on)} are switched on. Choose one of them.{_in_order(shown)}"


def _chosen(rows: list[Any], options: dict[str, Any]) -> tuple[str, list[str]]:
    """What the switches of these options say: the row that is solved, and the others that are on."""
    return next((r.choice_id for r in _solves_on(rows, options)), GRID), [r.choice_id for r in rows if r.group in WITH and _on(r, options)]


def _bad(text: str) -> HTTPException:
    return HTTPException(status_code=400, detail=f"Run choice: {text}")


def _read(raw: Any, rows: list[Any], shown: list[Any]) -> tuple[str | None, list[str] | None]:
    """``(solve, with)`` of a stated choice; ``None`` = not stated. A name that is not in the list is refused with the names that are."""
    if not isinstance(raw, dict) or set(raw) - {"solve", "with"}:
        raise _bad('give {"solve": what to solve, "with": [conditions]}.')
    solve, chosen = raw.get("solve") or None, raw.get("with")
    if isinstance(solve, list):
        if len(solve) > 1:
            raise _bad(f"a run solves one thing, and {' and '.join(map(str, solve))} are named.{_in_order(shown)}")
        solve = solve[0]
    if solve is not None and not isinstance(solve, str):
        raise _bad("solve must be one name.")
    if chosen is not None and (not isinstance(chosen, list) or not all(isinstance(c, str) for c in chosen)):
        raise _bad("with must be a list of names.")
    known, visible = {r.choice_id: r for r in rows}, {r.choice_id for r in shown}
    for name, groups in [(solve, (WHAT,)), *((c, WITH) for c in chosen or [])]:
        if name is None:
            continue
        if name in known and known[name].group == WHAT and groups != (WHAT,):
            raise _bad(f"{known[name].label} ({name}) is solved by a run of its own, and a run solves one thing.{_in_order(shown)}")
        if name not in known or known[name].group not in groups:
            valid = ", ".join(r.choice_id for r in shown if r.group in groups)
            raise _bad(f"{name!r} is not {'a thing to solve' if groups == (WHAT,) else 'a condition of a run'}. Valid: {valid}.")
        if name not in visible:
            raise HTTPException(status_code=400, detail=experimental.function_refusal(str((_entry(known[name]) or {}).get("id"))))
    return solve, chosen


def _shown(rows: list[Any], state: dict[str, str] | None) -> list[Any]:
    return rows if experimental.switch_is_on(state) else [r for r in rows if _entry(r) is None]


def into_options(state: dict[str, str] | None, stated: dict[str, Any] | None, options: dict[str, Any]) -> dict[str, Any]:
    """The options of a run that names its choice, with the switches the choice stands for; any other run is returned as it is.

    Args:
        state: the app state of the project, which has the switch of the experimental functions.
        stated: the options as they were sent.
        options: the same with those of the project.

    Raises:
        HTTPException: 400 for more than one thing to solve, for a name that is not in the list, for a switch stated against the choice, or for a choice that
            no run of the queue solves.
    """
    raw = options.get(OPTION_KEY)
    rest = {k: v for k, v in options.items() if k != OPTION_KEY}
    rows = registered()
    shown = _shown(rows, state)
    solve, chosen = (None, None) if raw is None else _read(raw, rows, shown)
    if solve is None and len(on := _solves_on(shown, rest)) > 1:
        raise _bad(_several(on, shown))
    if raw is None:
        return rest
    now = _chosen(rows, rest)
    solve, chosen_all = solve or now[0], now[1] if chosen is None else chosen
    row = next(r for r in rows if r.choice_id == solve)
    if row.way in _OWN_START:
        raise _bad(f"{row.label} is no run of the queue. Start it with {_OWN_START[row.way]}.")
    out = _options_of(rows, rest, solve, chosen_all)
    for r in rows:
        if r.option and r.option in (stated or {}) and _on(r, stated or {}) != _on(r, out) and (r.group == WHAT or chosen is not None):
            word = "on" if _on(r, stated or {}) else "off"
            raise _bad(f"options.{r.option} is stated as {word}, but the choice has {r.label} ({r.choice_id}) {'off' if word == 'on' else 'on'}. State one of them.")
    return out


def solved(options: dict[str, Any] | None) -> dict[str, Any]:
    """What a run with these options solves, for the queue, History and the result: ``{id, label, with: [label]}``."""
    options, rows = options or {}, registered()
    stage, chain = options.get("chainStage"), options.get("chainRun")
    if isinstance(chain, dict) and "rolling" in chain:  # the chain switched the windows of ST on; this is what the user had
        options = {**options, "rollingConfig": chain["rolling"] or {}}
    names = {r.choice_id: r for r in rows}
    solve, chosen = _chosen(rows, options)
    if isinstance(stage, dict) and "stages" in names:
        part = "LT" if stage.get("kind") == "invest" else "MT"
        return {"id": "stages", "label": f"{names['stages'].label}: {part}", "with": [names[c].label for c in chosen]}
    return {"id": solve, "label": names[solve].label if solve in names else solve, "with": [names[c].label for c in chosen]}


def refuse_export(options: dict[str, Any] | None) -> None:
    """400 when a run that names its choice has no single problem to write as an LP file."""
    raw = (options or {}).get(OPTION_KEY)
    solve = raw.get("solve") if isinstance(raw, dict) else None
    row = next((r for r in registered() if r.choice_id == solve), None)
    if row is not None and (why := row.without.get("exportLp")):
        raise _bad(f"{row.label}: {why}")


def _project_as_it_is(session_id: str, state: dict[str, str]) -> str:
    """A hash of the model and every setting: what the checks read."""
    return hashlib.sha256(json.dumps([session_id, model_store.model_fingerprint(session_id), state], sort_keys=True, default=str).encode()).hexdigest()


def _own_reasons(row: Any, session_id: str, seen: str) -> list[str]:
    """The reasons of a way with checks of its own, asked again only after the model or a setting changed (``seen``)."""
    if (kept := _own_checks.get(row.choice_id)) and kept[0] == seen:
        return kept[1]
    found = list(row.check(session_id))
    _own_checks[row.choice_id] = (seen, found)
    return found


def new_reasons(found: list[str], known: Iterable[str]) -> list[str]:
    """What ``found`` says beside ``known``, each thing once. Some checks join the sentences of others, so a text made only of texts
    that are there already is left out, and so is one that stands whole in another."""
    known = set(known)
    fresh = [r for r in found if r not in known]

    def joined(text: str) -> bool:
        for part in sorted({*known, *fresh} - {text}, key=len, reverse=True):
            text = text.replace(part, "")
        return not text.strip()

    left = [r for r in fresh if not joined(r)]
    return [r for r in left if not any(r != other and r in other for other in left)]


class _Asked:
    """The checks of a run of one project for any choice, each asked once."""

    def __init__(self, rows: list[Any], scenario: dict[str, Any], options: dict[str, Any], model: dict[str, Any], seen: str) -> None:
        global _last_asked
        self.rows, self.scenario, self.options, self.model = rows, scenario, options, model
        if _last_asked[0] != seen:
            _last_asked = (seen, {})
        self.known = _last_asked[1]

    def of(self, solve: str, chosen: Iterable[str]) -> list[str]:
        key = (solve, frozenset(chosen))
        if key not in self.known:
            options = _options_of(self.rows, self.options, solve, key[1])
            found = run_modes.refusals(self.scenario, options, self.model)
            if said := use("options.experimental_problem")(self.model, options):
                found.append(said)
            self.known[key] = found
        return self.known[key]

    def added(self, with_it: tuple[str, Iterable[str]], without: tuple[str, Iterable[str]]) -> list[str]:
        """What is refused with a row and not without it."""
        return new_reasons(self.of(*with_it), self.of(*without))


def _row(row: Any, chosen: bool, reasons: list[str], accepted: bool = True) -> dict[str, Any]:
    return {"id": row.choice_id, "label": row.label, "hint": row.hint, "chosen": chosen, "accepted": accepted, "available": not reasons, "reasons": reasons,
            "place": row.place, "item": row.item, "option": row.option, "way": row.way, "experimental": _entry(row) is not None,
            "notes": list(row.notes), "without": row.without, "alone": row.alone}


def listing(session_id: str, solve: str | list[str] | None = None, chosen: list[str] | None = None, *, pairs: bool = False) -> dict[str, Any]:
    """The list for one choice, or for what the project has switched on.

    Args:
        session_id: the session of the project.
        solve: what to solve; ``None`` = as the project.
        chosen: its conditions; ``None`` = as the project.
        pairs: also name for each row every other row it does not go with (``notWith``), which asks the checks once for each pair.

    Returns:
        ``solve`` / ``with`` (the choice; ``solve`` is ``None`` when the project has ``several`` on and none was named), ``ok`` and ``reasons`` (why it cannot start), ``problems`` (what the model and its settings are refused for with
        every choice), ``what`` (the things to solve) and ``how`` / ``add`` (the conditions; ``accepted`` = the thing to solve takes it at all), ``model`` (what of the model is in the run), ``left`` (rows that the project has on and
        that are not shown while the experimental functions are off), ``options`` (the blocks the choice changes in the project).
    """
    with use("required_inputs.read_once")():
        return _listing(session_id, solve, chosen, pairs)


def _listing(session_id: str, solve: str | list[str] | None, chosen: list[str] | None, pairs: bool) -> dict[str, Any]:
    state = model_store.get_app_state(session_id) or {}
    scenario, options = run_settings.payload_defaults(state)
    model = {**run_modes.session_model(session_id), **({app_state.SHEET: app_state.to_rows(state)} if state else {})}
    everything = registered()
    rows = _shown(everything, state)
    stated = _read({"solve": solve, "with": chosen}, everything, rows)
    now = _chosen(rows, options)
    several = [r for r in _solves_on(rows, options)] if stated[0] is None else []
    several = several if len(several) > 1 else []
    solve, chosen = None if several else stated[0] or now[0], now[1] if stated[1] is None else list(dict.fromkeys(stated[1]))
    seen = _project_as_it_is(session_id, state)
    asked = _Asked(everything, scenario, options, model, seen)
    whats, withs = [r for r in rows if r.group == WHAT], [r for r in rows if r.group in WITH]
    picked = next((r for r in whats if r.choice_id == solve), None)
    alone = picked.alone if picked else ""
    used = [] if alone else chosen
    queued = solve if solve and not alone else GRID

    empty = [] if model.get("buses") else _empty(asked)
    problems = empty or asked.of(GRID, ())
    what = []
    for row in whats:
        if row.check is not None:
            reasons = _own_reasons(row, session_id, seen)
        else:  # alone: a condition that it does not take is a matter of the conditions
            reasons = empty or asked.added((row.choice_id, ()), (GRID, ()))
        what.append(_row(row, row.choice_id == solve, reasons))
    others: dict[str, list[dict[str, Any]]] = {group: [] for group in WITH}
    for row in withs:
        mine = row.choice_id
        never = [alone] if alone else []
        if queued != GRID:  # refused for this thing to solve and not for the grid: it does not take it
            never = new_reasons(asked.added((queued, [mine]), (queued, ())), asked.added((GRID, [mine]), (GRID, ())))
        if never:
            reasons = never
        elif mine in used:
            reasons = asked.added((queued, used), (queued, [c for c in used if c != mine]))
        else:
            reasons = asked.added((queued, [*used, mine]), (queued, used))
        others[row.group].append(_row(row, mine in used, reasons, not never))
    if several:
        reasons, changed = [_several(several, rows)], {}
    elif alone:
        reasons = next(r["reasons"] for r in what if r["id"] == solve)
        changed = {}
    else:
        reasons = list(dict.fromkeys([*problems, *new_reasons(asked.of(solve, used), problems)]))
        final = _options_of(everything, options, solve, used)
        changed = {r.option: final.get(r.option) for r in everything if r.option and r.way == "queue" and final.get(r.option) != options.get(r.option)}
    if pairs:
        _name_pairs(asked, [*what, *others["how"], *others["add"]], {r.choice_id: r for r in rows})
    full = presets.fill_unset(scenario, options)
    return {
        "solve": solve, "several": [r.choice_id for r in several], "with": used, "ok": not reasons, "reasons": reasons, "problems": problems,
        "what": what, **others,
        "model": [{"id": r.choice_id, "label": r.label, "holds": r.holds(model, *full), "place": r.place, "item": r.item} for r in rows if r.group == MODEL and r.holds],
        "left": [r.label for r in everything if r not in rows and _on(r, options)], "options": changed,
    }


def _empty(asked: _Asked) -> list[str]:
    """Why a model without a bus cannot be solved, in the words of the check before a run."""
    return run_modes.model_errors(asked.scenario, asked.options, asked.model) or ["No model is loaded in this session."]


def _name_pairs(asked: _Asked, listed: list[dict[str, Any]], rows: dict[str, Any]) -> None:
    """Write ``notWith`` into the rows: ``[{id, reason}]`` for each pair that is refused and whose rows are not refused alone."""
    for r in listed:
        r["notWith"] = []

    def key(*ids: str) -> tuple[str, list[str]]:
        what = next((i for i in ids if rows[i].group == WHAT), GRID)
        return what, [i for i in ids if rows[i].group != WHAT]

    for i, a in enumerate(listed):
        for b in listed[i + 1:]:
            one, two = rows[a["id"]], rows[b["id"]]
            if GRID in (a["id"], b["id"]) or (one.group == two.group == WHAT):
                continue
            if said := one.alone or two.alone:
                reasons = [said]
            else:
                reasons = new_reasons(asked.of(*key(a["id"], b["id"])), [*asked.of(*key(a["id"])), *asked.of(*key(b["id"]))])
            if reasons:
                text = " ".join(reasons)
                a["notWith"].append({"id": b["id"], "reason": text})
                b["notWith"].append({"id": a["id"], "reason": text})
