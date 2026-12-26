"""Backend abstraction seam.

Ragnarok talks to exactly one optimisation backend per run. A *backend* is
anything that can take the in-memory workbook model plus run metadata and
return Ragnarok's result dict. PyPSA is the reference adapter
(:mod:`backend.run.engine.adapter`); the interface here is the only
contract a future backend has to satisfy.

The seam is intentionally small — ``run(model, scenario, options)``, and
``prepare`` with the same arguments, which stops before the solve (a dry run).
Building a native network is an internal detail of whichever backend needs it
(PyPSA's ``build_network`` is reused by the netCDF/HDF5 file converters, but that
is not part of this interface). The ``options`` dict is the "what to do" metadata —
it already carries pathway / rolling / stochastic / security-constrained /
force-LP flags, and ``options["backend"]`` selects the adapter.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class BackendError(Exception):
    """Raised when a requested backend is unknown or cannot fulfil a run."""


@runtime_checkable
class Backend(Protocol):
    """The contract every optimisation backend implements.

    Attributes:
        name: Stable machine identifier used in ``options["backend"]`` (e.g.
            ``"pypsa"``). Lower-case, no spaces.
        label: Human-readable name shown in the UI (e.g. ``"PyPSA"``).
    """

    name: str
    label: str

    def capabilities(self) -> dict[str, Any]:
        """Return a JSON-serialisable description of what this backend supports.

        Used by ``GET /api/backends`` so the frontend can show available
        backends and gate UI affordances (e.g. which study modes or run
        features a backend can honour).
        """
        ...

    def run(
        self,
        model: dict[str, list[dict[str, Any]]],
        scenario: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build, solve, and extract results for one case.

        Args:
            model: The in-memory workbook as ``{sheet: rows[]}``.
            scenario: Constraints, carbon price, discount rate, etc.
            options: Run metadata describing *what to do* (planning mode,
                rolling horizon, stochastic, security-constrained, solver
                tuning, currency). The backend reads only the
                keys it understands.

        A backend may take one more argument, ``progress`` (:class:`backend.run.engine.progress.Progress`): the queue passes it to a
        ``run`` that has it, and shows what it is told. A backend without it runs the same and shows no progress.

        Returns:
            Ragnarok's result dict, including the schema-driven
            ``outputs.{static,series}`` cache the frontend derives everything
            from.
        """
        ...

    def prepare(
        self,
        model: dict[str, list[dict[str, Any]]],
        scenario: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Do everything :meth:`run` does before it computes, and stop there (a dry run).

        Returns:
            ``{snapshots, components, variables, constraints, notes}``; ``variables`` and ``constraints`` are ``None``
            where there is no optimisation problem. What stops the build is raised as :meth:`run` raises it.
        """
        ...
