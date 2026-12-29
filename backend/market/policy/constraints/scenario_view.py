r"""One scenario of a stochastic run, seen as a run of its own, so that a limit is written once for each scenario.

PyPSA shares the capacities between the scenarios and gives each its own dispatch. A limit on dispatch therefore holds in every scenario by itself.

Algorithm:
    $$ \sum_t w_t \sum_g a_{g,s}\,p_{g,t,s} \;\{\le,\ge,=\}\; B \qquad \forall s $$
    ASCII: sum_t w[t] * sum_g a[g,s] * p[g,t,s]  (<=, >=, ==)  B  for every scenario s

    :math:`p_{g,t,s}`: dispatch in scenario s (MW), :math:`w_t`: snapshot weight (h), :math:`a_{g,s}`: use per MWh (1, or t/MWh), :math:`B`: the limit (MWh or t).
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any


class _Variables:
    def __init__(self, model: Any, scenario: str) -> None:
        self._model, self._scenario = model, scenario

    def __contains__(self, name: object) -> bool:
        return name in self._model.variables

    def __getitem__(self, name: str) -> Any:
        var = self._model.variables[name]
        return var.sel(scenario=self._scenario, drop=True) if "scenario" in var.dims else var


class _Model:
    """The linopy model with the variables of one scenario; the rows it adds carry the scenario in their name."""

    def __init__(self, model: Any, scenario: str) -> None:
        self._model, self._scenario = model, scenario
        self.whole = model  # linopy checks the type of a row's model
        self.variables = _Variables(model, scenario)

    def __getitem__(self, name: str) -> Any:
        return self.variables[name]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._model, name)

    def add_constraints(self, *args: Any, name: str, **kwargs: Any) -> Any:
        return self._model.add_constraints(*args, name=f"{name}[{self._scenario}]", **kwargs)


class ScenarioNetwork:
    """The tables of one scenario, with the model of the whole run."""

    def __init__(self, tables: Any, scenario: str) -> None:
        self._tables, self.scenario = tables, scenario
        self.model: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._tables, name)


def views_of(n: Any) -> list[ScenarioNetwork]:
    """One view for each scenario, made before the model exists; empty in a run without scenarios."""
    if n is None or not getattr(n, "has_scenarios", False):
        return []
    return [ScenarioNetwork(n.get_scenario(s), str(s)) for s in n.scenarios]


def each(n: Any, views: list[ScenarioNetwork]) -> Iterator[Any]:
    """The networks to write a limit for: ``n`` itself, or every scenario with the model of ``n``."""
    if not views:
        yield n
        return
    for view in views:
        view.model = _Model(n.model, view.scenario)
        yield view
