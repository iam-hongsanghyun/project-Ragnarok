"""The mago backend: ``options["backend"] = "mago"`` runs the project as a power market on mago's power pack."""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

from backend.app.core.session.session_store import _COMPONENT_SHEETS

from .project_run import read_run, write_project

logger = logging.getLogger("pypsa_gui.mago")


class MagoBackend:
    """Hands the project to the power pack and gives back the run it wrote."""

    name = "mago"
    label = "mago (agent-based)"

    def capabilities(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "solver": None,
            "studyModes": ["mago"],
            "features": {
                "singlePeriod": True,
                "carbonPrice": True,
                "agents": True,
                "pathway": False,
                "rollingHorizon": False,
                "stochastic": False,
                "securityConstrained": False,
                "customConstraints": False,
                "globalConstraints": False,
                "unitCommitment": False,
                "storage": True,
                "links": True,
                "lineLimitsInPrice": False,
                "redispatch": True,
            },
        }

    def run(
        self,
        model: dict[str, list[dict[str, Any]]],
        scenario: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run the project on the power pack.

        Raises:
            ValueError: With everything in the project the pack does not run, as the pack names it.
        """
        from mago_ragnarok.operations import power_project_run

        with tempfile.TemporaryDirectory(prefix="ragnarok-mago-") as folder:
            project, run = Path(folder) / "project.db", Path(folder) / "run.db"
            write_project(project, model, scenario or {}, options or {})
            done = power_project_run(str(project), str(run))
            logger.info("mago run: %d snapshots, %d series", done["snapshots"], len(done["series"]))
            return read_run(run)

    def prepare(
        self,
        model: dict[str, list[dict[str, Any]]],
        scenario: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write the project the power pack would get. The pack has no check without a run, so it is not called."""
        with tempfile.TemporaryDirectory(prefix="ragnarok-mago-") as folder:
            write_project(Path(folder) / "project.db", model, scenario or {}, options or {})
        return {"snapshots": len(model.get("snapshots") or []), "variables": None, "constraints": None,
                "components": {s: len(rows) for s, rows in model.items() if s in _COMPONENT_SHEETS and rows},
                "notes": ["The project was written for mago. mago checks it only when it runs."]}
