"""Generation plants: the plant types this part registers with the composite builder, and what their runs need beyond PyPSA.

The builder, the plant ids and the change sets are :mod:`backend.app.composites`: a plant is a group of ordinary PyPSA components with one id.

* :mod:`.catalog`         the types ``generator``, ``ccgt``, ``ocgt``, ``cofiring_simple``, ``cofiring_network`` and ``hydro_cascade`` with their fields
* :mod:`.thermal`         CCGT, OCGT and gas + H2 co-firing (simple generator / fuel network) builders
* :mod:`.cofiring`        the H2 blend-share constraint, a run option (:mod:`.options`)
* :mod:`.configurations`  operating configurations of a combined-cycle plant; ``_solve`` their rows, ``_results`` their results
* :mod:`.partload`, :mod:`.startcosts`  part-load efficiency, hot / warm / cold start costs
* :mod:`.hydro`, :mod:`.hydro_solve`    several dams on one river
* :mod:`.results`         what a run says of these types beside the figures every plant has
"""
