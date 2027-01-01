"""Pre-run guards that used to exist only in the browser's run handler (``App.tsx``).

A run submitted by anything other than the browser (MCP, a script, a plugin) must
be stopped for the same reasons the UI stops it, otherwise the typo'd carrier cap
"solves" with the cap silently skipped. :func:`run_input_problems` is called from
``run/queue/submit.py:_refuse_invalid_model`` and returns plain sentences the caller can act on.

Guards (each mirrors a check in ``handleRunModel``):

* empty / inverted snapshot window,
* custom-constraint DSL text that does not parse (the text the solver will use),
* an enabled carrier constraint whose carrier no generator carries,
* an engine Ragnarok does not have (an old project can name one that is gone),
* what the run itself refuses before it builds anything: a missing or unreadable option, modes that exclude each
  other, the guards of the modules, an ``overnight_cost`` without a ``discount_rate``. Without it such a run waited in
  the queue only to fail there.

DSL precedence (also documented in ``docs/backend.md``): the solver applies, in order,
``scenario.constraintSpecs`` (structured, what the UI sends) when the key is present,
else ``scenario.customDsl`` (text) when present, else the model's
``RAGNAROK_CustomDSL`` sheet. :func:`apply_model_dsl_fallback` does the last step at
submit time, so the snapshot a queued run carries already includes it.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from typing import Any

from fastapi import HTTPException

from backend.app.hook_registry.table import use

from .reference import validate_options_patch

generator_carriers = use("scenarios.generator_carriers")
parse_constraint_dsl = use("scenarios.parse_constraint_dsl")
read_custom_dsl = use("scenarios.read_custom_dsl")
unresolved_carrier_constraints = use("scenarios.unresolved_carrier_constraints")

_log = logging.getLogger(__name__)


def apply_model_dsl_fallback(model: dict[str, Any] | None, scenario: dict[str, Any] | None) -> dict[str, Any]:
    """Return ``scenario`` with the model's DSL sheet filled in when the run names no DSL.

    Only when BOTH ``constraintSpecs`` and ``customDsl`` are absent (``None``/missing).
    An explicitly empty value means "no DSL for this run" and is respected, so a UI
    run (which always sends ``constraintSpecs``, possibly ``[]``) and a re-run of a
    stored run are unchanged. The returned scenario is a copy.
    """
    out = dict(scenario or {})
    if out.get("constraintSpecs") is not None or out.get("customDsl") is not None:
        return out
    text = read_custom_dsl(model or {})
    if text.strip():
        out["customDsl"] = text
    return out


def window_problem(options: dict[str, Any] | None, model: dict[str, Any] | None = None) -> str | None:
    """The run window the solver will use is empty or inverted (``App.tsx`` first guard), or begins after the last snapshot."""
    opts = options or {}
    rows = len((model or {}).get("snapshots") or [])
    if rows and _num(opts.get("snapshotStart"), 0.0) >= rows:
        return f"the snapshot window begins at row {opts['snapshotStart']} (snapshotStart, counted from 0), and the model has {rows} snapshots. Set the window in Structure > Horizon > Window."
    start, end, count = opts.get("snapshotStart"), opts.get("snapshotEnd"), opts.get("snapshotCount")
    # Same precedence as network.build_network: snapshotCount wins, else end - start.
    if count in (None, ""):
        if end in (None, ""):
            return None  # no window given: the solver models every snapshot
        start_n = _num(start, 0.0)
        count = _num(end, math.nan) - start_n
    else:
        count = _num(count, math.nan)
    if not math.isfinite(count) or count <= 0:
        return (
            f"the snapshot window is empty (snapshotStart={start!r}, snapshotEnd={end!r}, "
            f"snapshotCount={opts.get('snapshotCount')!r}). Set snapshotEnd after snapshotStart, "
            "or omit all three to model every snapshot."
        )
    return None


def _num(value: Any, fallback: float) -> float:
    if isinstance(value, bool):
        return fallback
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return fallback
    return fallback


def dsl_problem(scenario: dict[str, Any] | None) -> str | None:
    """Syntax errors in the DSL text the solver will apply (``scenario.customDsl``)."""
    text = (scenario or {}).get("customDsl")
    if not isinstance(text, str) or not text.strip():
        return None
    errors = [line for line in parse_constraint_dsl(text) if "error" in line]
    if not errors:
        return None
    shown = "; ".join(f"line {e['lineNo']}: {e['error']}" for e in errors)
    return (
        f"{len(errors)} custom-constraint (DSL) line(s) have syntax errors and would NOT be applied ({shown}). "
        "Fix the text (scenario.customDsl or the model's RAGNAROK_CustomDSL sheet)."
    )


def carrier_problem(model: dict[str, Any] | None, scenario: dict[str, Any] | None) -> str | None:
    """Enabled carrier constraints that reference a carrier no generator uses."""
    constraints = [c for c in (scenario or {}).get("constraints") or [] if isinstance(c, dict)]
    carriers = generator_carriers(model or {})
    unresolved = unresolved_carrier_constraints(constraints, carriers)
    if not unresolved:
        return None
    names = ", ".join(f'"{c.get("label") or c.get("metric")}" (carrier "{c.get("carrier")}")' for c in unresolved)
    known = f"This model's generator carriers are: {', '.join(carriers)}." if carriers else "This model has no generator carriers."
    return (
        f"{len(unresolved)} enabled constraint(s) reference a carrier no generator uses, so the cap would be "
        f"silently skipped: {names}. {known} Fix the carrier or set enabled=false."
    )


def value_problem(scenario: dict[str, Any] | None) -> str | None:
    """Enabled constraints without a value: there is no limit to apply, and 0 would be a limit nobody asked for."""
    empty = [c for c in (scenario or {}).get("constraints") or [] if isinstance(c, dict) and c.get("enabled") and c.get("value") in (None, "")]
    if not empty:
        return None
    names = ", ".join(f'"{c.get("label") or c.get("metric")}"' for c in empty)
    return f"{len(empty)} enabled constraint(s) have no value: {names}. Enter the value (0 is a value too) or set enabled=false."


def missing_problems(model: dict[str, Any] | None, scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> list[str]:
    """Inputs that a switched-on option needs and nobody entered, and words that are none of the choices."""
    scenario, filled = use("scenarios.presets").fill_unset(scenario, options)
    return list(use("required_inputs.missing_inputs")(filled, model, scenario))


def option_name_problem(options: dict[str, Any] | None, scenario: dict[str, Any] | None = None) -> list[str]:
    """Names that the options, the scenario or a block or row in them do not have: what they state would be passed over."""
    return [*validate_options_patch(options or {}), *use("required_inputs.unknown_names")(options, scenario)]


def outage_problem(model: dict[str, Any] | None, options: dict[str, Any] | None) -> str | None:
    """Generators without an outage rate or repair time in a study that draws outages."""
    try:
        use("outages_app.partial_outages").refuse_blank(model or {}, options or {})
    except ValueError as exc:
        return str(exc)
    return None


def ramp_problem(model: dict[str, Any] | None, options: dict[str, Any] | None) -> str | None:
    """Units that state no ramp limit while the limits are on."""
    opts = options or {}
    try:
        use("network_engine.time_units").ramp_config_rows(model or {}, opts.get("rampConfig"), opts.get("controlSwitchesApplied"))
    except ValueError as exc:
        return str(exc)
    return None


def start_problems(model: dict[str, Any] | None, scenario: dict[str, Any] | None, options: dict[str, Any] | None) -> list[str]:
    """Every reason for which :func:`backend.run.engine.results.run_pypsa` would stop before it builds, in its own words and order.

    A chain sets the options of its stages itself, so only the rows of its model are read here; another engine has its own rules, which are left to the run.
    """
    if (options or {}).get("backend") not in (None, "", "pypsa"):
        return []
    problems: list[str] = []

    def attempt(step: Callable[..., Any], *args: Any) -> Any:
        try:
            return step(*args)
        except (HTTPException, ValueError) as exc:
            problems.append(str(getattr(exc, "detail", exc)))
        return None

    if (options or {}).get("chainRun"):
        attempt(use("network_engine.cost_basis").refuse_overnight_without_rate, model or {})
        return problems
    module_hooks = use("hook_registry.module_hooks")
    scenario, options = use("scenarios.presets").fill_unset(scenario, options)
    problems += use("engine.option_problems")(options, model, scenario)
    modes = attempt(use("engine.read_run_modes"), options)
    extras = attempt(use("engine.parse_optimise_options"), options)
    if modes is not None:  # without the modes a module cannot tell whether it is in use
        attempt(use("engine.refuse_mode_combinations"), modes)
        if modes.mga_enabled and (options.get("mgaConfig") or {}).get("slack") not in (None, ""):  # without one: a missing input
            attempt(use("engine.mga_slack"), options["mgaConfig"])
        if extras is not None and extras.risk_alpha is not None and not modes.stochastic.enabled:
            problems.append("riskPreference (Risk, CVaR) weighs the scenarios of a stochastic run, and stochasticConfig is off. Turn it on in Structure > Horizon > Stochastic or leave riskPreference out.")
        attempt(module_hooks.run_guards, module_hooks.RunContext(
            model=model or {}, scenario=scenario, options=options, oo=extras, pathway=modes.pathway, rolling=modes.rolling,
            stochastic=modes.stochastic, sampling=modes.sampling, sclopf_enabled=modes.sclopf_enabled, pf_enabled=modes.pf_enabled,
            contingency_enabled=modes.contingency_enabled, mga_enabled=modes.mga_enabled,
        ))
    attempt(use("network_engine.refuse_unreadable_curves"), model or {})
    if model:
        attempt(use("network_engine.time_units").refuse_absent, model)
    attempt(use("network_engine.cost_basis").refuse_overnight_without_rate, model or {})
    return problems


def run_input_problems(
    model: dict[str, Any] | None, scenario: dict[str, Any] | None, options: dict[str, Any] | None, *, after: Sequence[str] = ()
) -> list[str]:
    """Every reason not to start a run, as sentences (empty list = clear to run): a value that one module lacks does not hide what another lacks.

    ``after``: the errors of the model that were found before. They are not said again, and a check that cannot be made because of a fault that is
    already named is left out: it is made once that fault is mended.
    """
    problems: list[str] = []
    checks: tuple[Callable[[], str | list[str] | None], ...] = (
        lambda: use("engines.engine_problem")(options), lambda: window_problem(options, model), lambda: option_name_problem(options, scenario),
        lambda: use("scenarios.override_problems")(model or {}, (options or {}).get("modelOverrides")), lambda: dsl_problem(scenario),
        lambda: carrier_problem(model, scenario), lambda: value_problem(scenario), lambda: ramp_problem(model, options),
        lambda: missing_problems(model, scenario, options), lambda: outage_problem(model, options), lambda: start_problems(model, scenario, options),
    )
    for check in checks:
        try:
            said = check()
        except Exception:
            if not problems and not after:
                raise
            _log.warning("a check before the run could not be made on a model with other faults", exc_info=True)
            continue
        problems += [said] if isinstance(said, str) else said or []
    return [p for p in dict.fromkeys(problems) if p not in after]
