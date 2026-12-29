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
from .entities import RUN_KINDS, Portfolio, Scenario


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
    return worker.run(kind, portfolio, perils, scenario, options)
