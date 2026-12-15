"""The mago backend: the workbook run as an agent-based market on mago instead of an LP.

``options["backend"] = "mago"`` selects it. The network is built exactly as for PyPSA
(:func:`backend.pypsa.network.build_network`: every build step, the carbon price, time units), then
:func:`.run.run_mago` runs it on mago's power pack. Run modes that reshape the LP (pathway, rolling,
stochastic, SCLOPF, power flow, contingency, MGA, sampled blocks, the market simulation) do not
apply and are refused, as is anything :mod:`.world` cannot model yet.
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.app.run_options_reference import RunOption, register_options

from .world import MagoUnsupported, defaults

_MODES = {
    "pathwayConfig": "a multi-investment pathway",
    "rollingConfig": "rolling horizon",
    "stochasticConfig": "stochastic mode",
    "samplingConfig": "sampled snapshot blocks",
    "securityConstrainedConfig": "security-constrained (SCLOPF)",
    "powerFlowConfig": "power-flow study mode",
    "contingencyConfig": "N-1 contingency analysis",
    "mgaConfig": "MGA near-optimal exploration",
    "marketSimConfig": "the rule-based market simulation",
}

_TYPES = {str: "string", int: "number", float: "number", bool: "boolean", list: "array", dict: "object"}

# options.magoConfig in the run-options reference (describe_run_options), from defaults.json: one source of truth.
register_options([
    RunOption("options.magoConfig", "object", "Settings of the mago backend (options.backend = 'mago'); a missing field takes its default.",
              {k: v["value"] for k, v in defaults()["parameters"].items()}, reader="backend/mago/world.py (settings)",
              source="api", group="magoConfig"),
    *(RunOption(f"options.magoConfig.{k}", _TYPES.get(type(v["value"]), "any"), f"{v['about']} (default: an assumption)", v["value"], v["unit"] or None,
                reader="backend/mago/world.py (settings)", source="api", group="magoConfig")
      for k, v in defaults()["parameters"].items()),
])


def refuse_modes(options: dict[str, Any]) -> None:
    """Raise a 400 naming every enabled run mode the mago backend does not run."""
    on = [label for key, label in _MODES.items() if bool((options.get(key) or {}).get("enabled", False))]
    if on:
        raise HTTPException(status_code=400, detail="The mago backend runs one plain period; turn off "
                            + ", ".join(on) + ", or run on PyPSA.")


class MagoBackend:
    """Agent-based market simulation on mago (the ABSD core)."""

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
            "settings": defaults()["parameters"],
        }

    def run(
        self,
        model: dict[str, list[dict[str, Any]]],
        scenario: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from backend.pypsa.network import build_network

        from .run import run_mago

        options = options or {}
        refuse_modes(options)
        network, notes = build_network(model, scenario, options)
        owner_column = str(
            options.get("ownerColumn") or (options.get("merchantConfig") or {}).get("ownerColumn") or "owner"
        )
        try:
            return run_mago(
                network,
                currency=str(options.get("currencySymbol", "$")),
                notes=notes,
                model=model,
                owner_column=owner_column,
                config=options.get("magoConfig") or {},
            )
        except MagoUnsupported as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
