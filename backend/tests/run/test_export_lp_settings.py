"""The LP export writes the problem of the run the project's settings describe."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.tests.run.test_queue_dry_run import SID, client, grid, store  # noqa: F401 - client is a fixture


def test_lp_export_uses_the_projects_settings(client: TestClient) -> None:  # noqa: F811
    def export(**body: Any) -> tuple[dict[str, Any], str]:
        got = client.post("/api/optimise/export-lp", json={"sessionId": SID, "fileName": "x.lp", **body})
        assert got.status_code == 200, got.text
        return got.json(), Path(got.json()["path"]).read_text(encoding="utf-8")

    store({"snapshotStart": 0, "snapshotEnd": 4})
    whole, _ = export()
    store({"snapshotStart": 0, "snapshotEnd": 2})
    half, _ = export()
    assert half["variables"] * 2 == whole["variables"]
    assert export(options={"snapshotStart": 0, "snapshotEnd": 4})[0]["variables"] == whole["variables"]  # what is stated wins
    limited = {**grid(), "RAGNAROK_CustomDSL": [{"line": 1, "text": "gen(coal) <= 77"}]}
    export(options={"snapshotCount": 2})
    store({"snapshotStart": 0, "snapshotEnd": 2}, limited)
    capped, text = export()
    assert capped["constraints"] == half["constraints"] + 1 and "77" in text
