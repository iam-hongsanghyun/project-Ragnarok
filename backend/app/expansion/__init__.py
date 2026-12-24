"""What may still be built: the one calculation for every part of the system.

* :mod:`.rules`: the three rules that differ (MW begun in a year, MW standing in all later years, growth per period);
* :mod:`.building`: MW left and room of a project, the yearly limits and the queue of what waits; :mod:`.lines`: MW added to a line;
* :mod:`.total_limits`: the greatest total at a place;
* ``backend/app/utils/capacity.py``: fixed plus variable MW inside a solve. It reads no table of the market, so the solver code can use it without this folder;
* :mod:`.parts`: generation, renewables, storage and network register their own assets here from ``backend/<part>/expansion/hooks.py``;
* :mod:`.view`, :mod:`.edit`: the limits (``RAGNAROK_SimBuildLimits``) as the screen and the MCP tools show and edit them.
  ``backend/app/expansion_view``: the room by part.
"""
