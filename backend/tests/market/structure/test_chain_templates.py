"""Templates of the chain: each can run, gives a definition that is recognised, and reaches the project over HTTP and MCP."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from backend.app.events import events_bus
from backend.app.session import model_store
from backend.app.hook_registry import module_hooks
from backend.market.structure.stages.chain import definition, stages, templates
from backend.run.engine import rolling
from backend.tests.market.structure.test_chain_paths import SCENARIO, _model
from backend.tests.market.structure.test_chain_run import BASE, client, store  # noqa: F401 - fixture


@pytest.mark.parametrize("name", templates.DEFINITIONS)
def test_a_template_passes_the_check_and_comes_back_unchanged(name: str) -> None:
    chain = templates.get(name)
    assert definition.check(chain) == chain
    chain["links"].reverse()
    assert templates.recognise(definition.check(chain)) == name
    chain["links"][0]["method"] = "hard"
    assert templates.recognise(definition.check(chain)) is None
    module_hooks.run_submit({"model": _model(limit=True), "scenario": dict(SCENARIO), "options": {**BASE, "chainRun": templates.get(name)}})


def test_the_standard_chain_is_a_template() -> None:
    assert templates.recognise(definition.standard()) == "lt-pasa-mt-st/project"
    assert {t["id"] for t in templates.listed()} == set(templates.DEFINITIONS)


def test_templates_and_problems_over_http_and_mcp(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from backend.mcp import server
    from backend.mcp.tools.structure import chain as chain_tools

    model_store.save_model("default", _model(limit=True), filename="case.xlsx", scenario_name="")
    told: list[Any] = []
    monkeypatch.setattr(events_bus, "publish", lambda *args: told.append(args))

    class Direct:
        session_id = "default"

        async def _get(self, path: str, params: dict[str, Any]) -> Any:
            return client.get(path, params=params).json()

        async def _post(self, path: str, body: dict[str, Any]) -> Any:
            res = client.post(path, json=body)
            assert res.status_code == 200, res.text
            return res.json()

    monkeypatch.setattr(server, "_client", Direct())

    async def go() -> None:
        await chain_tools.set_chain_definition(template="mt-st/fast", confirm=True)
        assert ("default", "session.appState", {"keys": [definition.STATE_KEY]}) in told  # what an open tab listens to
        seen = await chain_tools.get_chain_definition()
        assert (seen["template"], seen["definition"], seen["problems"]) == ("mt-st/fast", templates.get("mt-st/fast"), [])
        assert [(k["label"], "stepHours" in k["settings"]) for k in seen["kinds"]] == [("LT", False), ("PASA", False), ("MT", True), ("ST", False)]
        full = await chain_tools.get_chain_definition(settings=True)
        window = next(s for s in full["kinds"][3]["settings"] if s["key"] == "windowHours")
        assert (window["startingValue"], window["onlyWith"]) == (None, ["window", "hours"])

    asyncio.run(go())
    wrong = {**templates.get("mt-st/fast"), "links": []}
    tried = client.post("/api/chain/definition", json={"definition": wrong, "apply": False}).json()
    assert (tried["applied"], tried["template"], tried["definition"]) == (False, None, wrong) and "nothing passes" in tried["problems"][0]["message"]
    assert client.post("/api/chain/definition", json={"definition": wrong}).status_code == 400
    assert client.post("/api/chain/definition", json={"template": "mt-st/slow"}).status_code == 400
    # A chain that is still being put together on the screen is in the project too: it can be read, and the preview says what is missing.
    model_store.set_app_state("default", {definition.STATE_KEY: json.dumps(wrong)}, replace=False)
    assert client.get("/api/chain").json()["problems"] == tried["problems"]
    preview = client.post("/api/chain/preview", json={"options": BASE}).json()
    assert not preview["canRun"] and preview["problems"] == tried["problems"]


def test_windows_that_are_not_stated_are_those_the_solver_uses() -> None:
    cfg = rolling.parse_rolling_config({"enabled": True})
    assert f"windows of {cfg.horizon_snapshots} snapshots" in definition.about(definition.standard(), {}, 0.25, "target")
    assert stages._window_hours({}, 2.0) == 2.0 * cfg.horizon_snapshots
