"""Network-security module: does the network carry a dispatch?

* a **power flow** instead of an optimisation (``powerFlowConfig``, :mod:`backend.pypsa.results.power_flow`);
* the **N-1 study** of a dispatch (``contingencyConfig``, :mod:`backend.pypsa.results.contingency`);
* the **AC check** of an optimised dispatch on a copy (``nonLinearPowerFlowAfterOptimise``, :mod:`backend.pypsa.ac_feasibility`);
* what the **phase shifters** were set to (:mod:`backend.pypsa.results.phase_shift`).

Hooks are declared in :mod:`.hooks`. N-1 inside the optimisation (``securityConstrainedConfig``) is PyPSA's own solve and stays in the engine.
"""
