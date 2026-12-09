"""mago backend: runs a Ragnarok model as an agent-based market on mago (the ABSD core).

mago is used as a library, as PyPSA is (``backend/requirements.txt`` pins it). ``world`` writes a
built network as mago power-pack world tables, ``run`` runs it and maps the result back, ``adapter``
is the :class:`~backend.app.backends.base.Backend`.
"""
