"""The two baselines in the place of the actors: ``run(tables, step) -> {"decisions", "state_memory"}``, so the clock, the dispatch and the ledger stay the same.

:func:`run_yearly` (way 2) decides every year with what is known then. For every time from decision to operation that something has, it solves the year in which a
decision of today comes online, and takes the decisions that cannot wait: those with exactly that lead time. :func:`run_whole` (way 1) solves all years at
once in the first step and carries the plan out year by year; the plan waits in ``state_memory``.

Actors are not given buses, plants, lines and series. :func:`with_sheets` gives them to a baseline.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from .assets import opening
from .costs import lines
from .demand import hourly_decisions, monthly_decisions, yearly_decisions
from .inputs import OWNER, SETTINGS, Settings, settings_of
from .solve import Answer, Choice, Task, solve

ExchangeError = use("exchange.ExchangeError")
definitions = use("exchange.definitions")
is_blank = use("exchange.is_blank")
rows_of = use("exchange.rows_of")
PROJECTS = use("project_finance.PROJECTS")

#: name of the way -> what the comparison calls it.
WAYS = {"whole": "one optimisation of all years, with full foresight", "yearly": "an optimisation made again every year, with what is known then",
        "actors": "the simulation of the actors"}
PLAN_ROW, EXPECTED = "plan", "expected"


def _policy(step: Row) -> str:
    return "" if is_blank(step.get("policy")) else str(step["policy"])


def _leads(tables: Tables, settings: Settings) -> list[int]:
    found = {p.whole("lead_years") for p in rows_of(tables, PROJECTS)} | {c.whole("lead_years", 1) for c in lines(tables).values()}
    if settings.word("retirement") == "whole":
        found.add(settings.whole("retire_years", 0, "retirement is whole"))
    return sorted(found)


def decide_year(tables: Tables, year: int, policy: str = "", span: int = 1) -> tuple[Choice, dict[int, Answer]]:
    """Way 2 for one step: what must be decided in ``year``, and the solve behind every target year.

    ``span``: years that the step covers. All of them are decided in ``year``, with what is known then: the target years are solved in order, and what was decided for
    an earlier one holds in the next.

    With ``foresight_years`` = N the years ``year`` to ``year`` + N - 1 are solved together with what is known in ``year``, later ones reduced by ``discount_rate``, and the
    decisions of this step are taken from that one answer. What takes N years or more to come online is not chosen.
    """
    settings, fixed, answers = settings_of(tables), {}, {}
    last = settings.whole("last_year", 1)  # the same end as way 1, which decides nothing that comes online later
    leads: dict[tuple[str, str], int] = {("build", str(p.row["project"])): p.whole("lead_years") for p in rows_of(tables, PROJECTS)}
    leads |= {("expand_line", name): c.whole("lead_years", 1) for name, c in lines(tables).items()}
    now = range(year, year + span)
    if settings.has("foresight_years"):
        ahead = list(range(year, min(year + max(settings.whole("foresight_years", 1), span) - 1, last) + 1))
        if not ahead:
            return {}, {}
        answer = solve(Task(tables, year, ahead, policy, settings.number("discount_rate", 0, why="foresight_years is stated") if len(ahead) > 1 else 0.0, known=year))
        notice = settings.whole("retire_years", 0) if settings.word("retirement") == "whole" else 0
        return {k: mw for k, mw in answer.choice.items() if k[2] - (notice if k[0] == "retire" else 0) in now}, {year: answer}
    for target in sorted({y + n for y in now for n in _leads(tables, settings) if y + n <= last}):
        answer = solve(Task(tables, year, [target], policy, fixed=dict(fixed)))
        answers[target] = answer
        # What comes online in the solved year only when it is decided in this step. The rest can still be decided later.
        fixed |= {(kind, name, target - own): answer.choice.get((kind, name, target - own), 0.0) for (kind, name), own in leads.items() if target - own in now}
        fixed |= {k: mw for k, mw in answer.choice.items() if k[0] == "retire" and k[2] - settings.whole("retire_years", 0) in now and k not in fixed}
    return {k: v for k, v in fixed.items() if v > 0}, answers


def decide_all(tables: Tables, first: int, policy: str = "") -> Answer:
    """Way 1: one solve of all years to ``last_year``."""
    settings = settings_of(tables)
    last = settings.whole("last_year", 1)
    if last < first:
        raise ExchangeError(f"{SETTINGS}: last_year is {last}, before {first}")
    return solve(Task(tables, first, list(range(first, last + 1)), policy, settings.number("discount_rate", 0)))


def decisions(tables: Tables, step: Row, choice: Choice, answers: dict[int, Answer], year: int) -> list[Row]:
    """The rows of the table ``decisions`` for what is decided in ``year``."""
    settings, out = settings_of(tables), []
    notice = settings.whole("retire_years", 0) if settings.word("retirement") == "whole" else 0
    owners = {str(a["asset"]): str(a["actor"]) for a in opening(tables)}
    projects = {str(p.row["project"]): p for p in rows_of(tables, PROJECTS)}
    wide = lines(tables)
    many = len(next(iter(answers.values())).years) > 1

    def goal(y: int) -> str:
        return f"least cost of {min(next(iter(answers.values())).years)} to {max(next(iter(answers.values())).years)} together" if many else f"least cost of {y}"

    for (kind, name, y), mw in sorted(choice.items()):
        if y != year + (notice if kind == "retire" else 0):
            continue
        row: Row = {"step": step["step"], "kind": kind, "subject": name, "quantity": mw, "unit": "MW"}
        if kind == "build":
            online = year + projects[name].whole("lead_years")
            cost = (answers.get(online) or next(iter(answers.values()))).costs[name, year]
            row |= {"actor": cost.actor, "time": str(year), "reason": f"{goal(online)}: it costs {cost.in_year(0):.6g} currency/MW a year from {online}"}
        elif kind == "expand_line":
            online = year + wide[name].whole("lead_years", 1)
            row |= {"actor": wide[name].text("actor"), "time": str(year), "reason": f"{goal(online)} with the stated plan as the least: online in {online}"}
        else:
            row |= {"actor": owners[name], "time": str(y), "reason": f"{goal(y)}: its fixed cost is more than what it saves"}
        out.append(row)
    return out


def expected(way: str, answers: dict[int, Answer]) -> list[Row]:
    """What the solves expect of each year, kept with the state so that the comparison can hold it against what happened."""
    return [{"actor": OWNER, "decision": EXPECTED, "name": way, "item": str(y), "value": json.dumps({**figures, "notes": a.notes})}
            for a in answers.values() for y, figures in a.years.items()]


def _is_plan(row: Row) -> bool:
    return row["actor"] == OWNER and row["decision"] == PLAN_ROW


def _dump(answer: Answer) -> str:
    return json.dumps({"choice": [[*k, v] for k, v in answer.choice.items()], "costs": [[*k, c.actor, c.capital, c.fixed, c.life] for k, c in answer.costs.items()],
                       "years": sorted(answer.years), "notes": answer.notes})


def _load(text: str) -> Answer:
    from .costs import Cost

    kept = json.loads(text)
    costs = {(p, int(v)): Cost(actor, capital, fixed, int(life)) for p, v, actor, capital, fixed, life in kept["costs"]}
    return Answer({(k, n, int(v)): mw for k, n, v, mw in kept["choice"]}, {}, costs, {y: {} for y in kept["years"]}, 0.0, kept["notes"])


def whole_year(tables: Tables, step: Row, year: int) -> Tables:
    kept = next((r for r in tables.get("state_memory") or [] if _is_plan(r)), None)
    memory: list[Row] = []
    if kept is None:
        answer = decide_all(tables, year, _policy(step))
        memory = [{"actor": OWNER, "decision": PLAN_ROW, "name": "whole", "value": _dump(answer)}, *expected("whole", {year: answer})]
    else:
        answer = _load(str(kept["value"]))
        if year not in answer.years:
            raise ExchangeError(f"{SETTINGS}: last_year is {max(answer.years)}, and the run asks for the decisions of {year}")
    return {"decisions": decisions(tables, step, answer.choice, {year: answer}, year), "state_memory": memory}


def _yearly_year(tables: Tables, step: Row, year: int) -> Tables:
    choice, answers = decide_year(tables, year, _policy(step))
    return {"decisions": decisions(tables, step, choice, answers, year) if answers else [], "state_memory": expected("yearly", answers)}


def _run(way: Callable[[Tables, Row, int], Tables], tables: Tables, step: Row) -> Tables:
    settings, stage, year = settings_of(tables), step["stage"], int(str(step["start"])[:4])
    if tables.get("decisions"):  # asked again because the capacity check is short: a baseline has already said all it would
        return {"decisions": [r for r in tables["decisions"] if r["step"] == step["step"]]}
    if stage == "LT":
        # The finance part has not been told of the new use yet; the solves read the path themselves.
        found = way(tables, step, year)
        return {**found, "decisions": found["decisions"] + yearly_decisions(tables, settings, step, year)}
    if settings.word("demand") == "run":
        return {"decisions": monthly_decisions(tables, settings, step) if stage == "MT" else hourly_decisions(tables, step)}
    return {"decisions": []}


def run_yearly(tables: Tables, step: Row) -> Tables:
    """Way 2 as the actors of a run. The tables must hold the project's sheets (:func:`with_sheets`)."""
    return _run(_yearly_year, tables, step)


def run_whole(tables: Tables, step: Row) -> Tables:
    """Way 1 as the actors of a run."""
    return _run(whole_year, tables, step)


def _with(run: Callable[[Tables, Row], Tables], sheets: Tables) -> Callable[[Tables, Row], Tables]:
    own = set(definitions())  # what the run changes; of the plants and snapshots the clock may show actors a part only

    def part(tables: Tables, step: Row) -> Tables:
        return run({**sheets, **{k: v for k, v in tables.items() if k in own}}, step)

    part.decides_lines = run.decides_lines  # type: ignore[attr-defined]
    return part


#: They decide the lines too, so the clock asks no owner of a line: every year again, or once for all years.
run_yearly.decides_lines, run_whole.decides_lines = "yearly", "once"  # type: ignore[attr-defined]
#: The clock calls these with the project's sheets, because it gives actors neither grid nor plants nor series.
run_yearly.with_sheets = lambda sheets: _with(run_yearly, sheets)  # type: ignore[attr-defined]
run_whole.with_sheets = lambda sheets: _with(run_whole, sheets)  # type: ignore[attr-defined]
