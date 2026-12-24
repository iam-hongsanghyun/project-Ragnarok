"""What the companies may still build: the tables of the market simulation read by the one calculation of ``backend/app/expansion``.

* :mod:`.building`: MW left and room of a project, the yearly limits and the queue of what waits; :mod:`.lines`: MW added to a line;
* :mod:`.total_limits`: the greatest total at a place;
* :mod:`.view`, :mod:`.edit`: the limits (``RAGNAROK_SimBuildLimits``) as the screen and the MCP tools show and edit them;
* :mod:`.projects`: the projects and lines with what is left of them, by part of the system. :mod:`.hooks` registers it, and the limits, for the room by part.
"""
