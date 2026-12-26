"""Where a run says how far it is. The caller passes something that listens (:mod:`backend.run.queue.progress.solve_progress`); without it nothing is reported."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

STAGE_BUILDING = "building"
STAGE_SOLVING = "solving"
STAGE_RESULTS = "results"


class Progress(Protocol):
    """What a run tells while it goes on. A module with these functions fits too."""

    def stage(self, name: str) -> None:
        """The run enters a phase, one of the ``STAGE_*`` values."""

    def set_solve_count(self, count: int) -> None:
        """The number of problems a rolling run solves one after another."""

    def with_solver_log(self, solver_options: dict[str, Any], solver_name: str) -> dict[str, Any]:
        """The solver options, with a log file where the listener reads one."""

    def track_solves(self, extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
        """``extra_functionality`` that also says when a problem goes to the solver."""


class Silent:
    """Listens to nothing and changes nothing."""

    def stage(self, name: str) -> None:
        pass

    def set_solve_count(self, count: int) -> None:
        pass

    def with_solver_log(self, solver_options: dict[str, Any], solver_name: str) -> dict[str, Any]:
        return solver_options

    def track_solves(self, extra_functionality: Callable[[Any, Any], None]) -> Callable[[Any, Any], None]:
        return extra_functionality


SILENT = Silent()
