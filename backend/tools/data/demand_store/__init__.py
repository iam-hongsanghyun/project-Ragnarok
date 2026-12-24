"""Self-hosted historical hourly demand database (TODO D2).

* :mod:`.catalogue` - what each series measures, licences, area naming
* :mod:`.parsers`   - upstream file -> hourly MW frames (pure)
* :mod:`.store`     - parquet slices, manifest, validation, atomic writes
* :mod:`.refresh`   - the refresh CLI (``python -m backend.tools.data.demand_store.refresh``)

The Data-view importer lives in ``importers/databases/demand_db``; the REST routes in
``tools/data/routes_demand_db.py``; the MCP tools in ``backend/mcp/tools/tools/importers.py``.
"""
