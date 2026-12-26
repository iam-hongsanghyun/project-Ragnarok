"""What may still be built: what every part of the system shares.

* :mod:`.rules`: the three rules that differ (MW begun in a year, MW standing in all later years, growth per period);
* :mod:`.growth`: the third rule inside a solve, in place of PyPSA's row where units of the carrier already stand;
* :mod:`.parts`: generation, renewables, storage and network register their own assets here from ``backend/<part>/expansion/hooks.py``, and the market
  simulation what its tables limit;
* ``backend/app/utils/capacity.py``: fixed plus variable MW inside a solve;
* ``backend/market/market/companies/build_limits``: the projects, the limits (``RAGNAROK_SimBuildLimits``) and the queue of what waits;
* ``backend/app/expansion_view``: the room by part.
"""
