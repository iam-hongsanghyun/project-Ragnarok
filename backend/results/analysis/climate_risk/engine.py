"""Physical-risk engine: every run kind is computed by the CLIMADA worker, or not at all.

The compute runs in a separate Python 3.11 conda env (CLIMADA cannot be imported
here), invoked over a request.json / result.json subprocess contract (see
:mod:`.worker`). All run kinds (physical, uncertainty, cost-benefit,
supply-chain, calibration, forecast) go through :func:`run_kind`.

There are no stand-in numbers: when CLIMADA is not installed, is turned off, or
fails, :func:`run_kind` raises :class:`~.worker.WorkerError` with the reason and
the store ends the run with status ``error``.
"""
from __future__ import annotations

from typing import Any

from . import worker
from .entities import RUN_KINDS, MeasureSpec, Portfolio, Scenario

# Default adaptation-measure set when a cost-benefit run supplies none: (name,
# cost as a fraction of total portfolio value, fractional damage reduction).
_DEFAULT_MEASURES: tuple[tuple[str, float, float], ...] = (
    ("Flood defences", 0.005, 0.25),
    ("Structural retrofit", 0.015, 0.40),
    ("Early-warning system", 0.001, 0.10),
    ("Parametric insurance", 0.008, 0.30),
)


def _default_measure_specs(portfolio: Portfolio) -> list[MeasureSpec]:
    """The default adaptation-measure set, costed as fractions of portfolio value."""
    total_value = sum(a.value for a in portfolio.assets)
    return [
        MeasureSpec(name=name, cost=round(frac * total_value, 2), damageReduction=dr)
        for name, frac, dr in _DEFAULT_MEASURES
    ]


def run_kind(
    kind: str,
    portfolio: Portfolio,
    perils: list[str],
    scenario: Scenario,
    options: dict[str, Any],
) -> Any:
    """Compute one run on the CLIMADA worker.

    Args:
        kind: One of :data:`~.entities.RUN_KINDS`.
        portfolio: The session portfolio.
        perils: Peril ids for peril-driven kinds.
        scenario: Climate scenario context (``rcp`` + ``horizon``).
        options: Kind-specific parameters (``nSamples``, ``measures``, ``peril``,
            ``discountRate``, ``mriotType``, ``mriotYear``).

    Returns:
        The kind's result model (see the ``RunResult`` union in :mod:`.entities`).

    Raises:
        ValueError: for an unknown run kind.
        worker.WorkerError: when CLIMADA cannot do the run; the message is the reason.
    """
    if kind not in RUN_KINDS:
        raise ValueError(f"unknown run kind '{kind}'")
    options = dict(options)
    if kind == "cost-benefit" and not options.get("measures"):
        options["measures"] = _default_measure_specs(portfolio)  # the worker has no default
        result = worker.run(kind, portfolio, perils, scenario, options)
        named = ", ".join(f"{m.name} ({m.cost:,.0f} {portfolio.currency}, {m.damageReduction:.0%} less damage)" for m in options["measures"])
        note = f"No measures were given: four built-in examples are calculated, priced as shares of the portfolio value: {named}."
        return result.model_copy(update={"detail": f"{result.detail}. {note}" if result.detail else note})
    return worker.run(kind, portfolio, perils, scenario, options)
