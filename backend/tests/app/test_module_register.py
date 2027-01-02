"""The register of the modules (``backend/data/config/modules.json``): it is what the modules state now, and every input has an address."""
from __future__ import annotations

import importlib.util
import json
import uuid
from collections import Counter
from types import ModuleType

import pytest
from fastapi.testclient import TestClient

from backend import experimental, module_register
from backend.app.hook_registry import module_hooks as mh
from backend.app.main import app
from backend.mcp.catalogue import SHEETS
from backend.module_register import Address, AddressError
from backend.paths import BACKEND_DIR, PART_FOLDERS, REPO_ROOT
from backend.run.scenarios import run_settings

SCREEN = REPO_ROOT / "frontend" / "Ragnarok_default" / "src"
needs_frontend = pytest.mark.skipif(not SCREEN.is_dir(), reason="the sources of the screen are not in this installation")
#: Written by the Flow, which another change gives its statement.
NOT_STATED = {"RAGNAROK_Assumptions"}


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("modules_script", REPO_ROOT / "scripts" / "hook_tree" / "modules.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def register() -> dict:
    return module_register.load()


def _items(register: dict) -> list[dict]:
    return [item for fn in register["functions"] for item in fn["items"]]


@needs_frontend
def test_the_file_is_what_the_modules_state_now(script: ModuleType) -> None:
    now, homeless = script.build()
    assert homeless == [], "stated for a page that no menu.tsx has"
    assert script.as_text(now) == module_register.PATH.read_text(encoding="utf-8"), "run: python scripts/hook_tree/modules.py"


@needs_frontend
def test_every_function_folder_is_in_it(register: dict) -> None:
    assert {fn["folder"] for fn in register["functions"]} == {p.parent.relative_to(SCREEN).as_posix() for p in SCREEN.rglob("menu.tsx")}
    listed = {fn["backend"] for fn in register["functions"]} | set(register["withoutMenu"])
    for part in PART_FOLDERS:
        for folder in (f for f in (BACKEND_DIR / part).iterdir() if f.is_dir() and any(f.rglob("*.py"))):
            assert {f"backend/{part}", f"backend/{part}/{folder.name}"} & listed, f"backend/{part}/{folder.name} is not in the register"


def test_every_sheet_and_setting_has_an_owner(register: dict) -> None:
    assert set(SHEETS) - set(register["sheets"]) == NOT_STATED
    stated = Counter(s for fn in register["functions"] for item in fn["items"] for s in (item["inputs"] or {}).get("settings", ()))
    assert set(run_settings.by_key()) - set(stated) == set()
    assert {s for s, n in stated.items() if n > 1} == {"retirementConfig", "networkConfig"}  # the calculation of three parts; numbers of two modules


def test_what_is_experimental_belongs_to_an_experimental_page(register: dict) -> None:
    pages = {(fn["id"], item["id"]): item for fn in register["functions"] for item in fn["items"]}
    for entry in experimental.load_experimental_config()["entries"]:
        items = [pages[entry["function"], name] for name in entry["items"]]
        assert all(item["experimental"] for item in items)
        for where, names in (("sheets", entry.get("sheets") or []), ("settings", entry.get("options") or [])):
            has = {name for item in items for name in (item["inputs"] or {}).get(where, ())}
            assert set(names) <= has, f"{entry['id']}: {sorted(set(names) - has)} is stated by another page"


def test_every_run_choice_is_in_it(register: dict) -> None:
    assert {c["id"] for item in _items(register) for c in item["solves"]} == {c.choice_id for hook in mh.hooks("run_choice") for c in hook.fn()}


def test_a_removed_folder_is_gone_without_a_new_file(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    for fn in module_register.load()["functions"]:
        if fn["backend"] and fn["id"] != "market/fuel":
            (tmp_path / fn["backend"]).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(module_register, "REPO_ROOT", tmp_path)
    left = module_register.load()
    assert "market/fuel" not in {fn["id"] for fn in left["functions"]}
    assert "RAGNAROK_FuelContracts" not in left["sheets"] and "generators" in left["sheets"]


@pytest.mark.parametrize(("address", "text"), [
    (Address("generators", ("Gas 1",), "marginal_cost"), "generators / Gas 1 / marginal_cost"),
    (Address("RAGNAROK_BuyTariffs", ("T", "energy"), "price", "dear"), "RAGNAROK_BuyTariffs / T | energy / price @ dear"),
    (Address("loads-p_set", ("Load A",)), "loads-p_set / Load A"),
    (Address("carbonPrice", case="a@b"), "carbonPrice @ a\\@b"),
    (Address("RAGNAROK_Rolling"), "RAGNAROK_Rolling"),
    (Address("RAGNAROK_FuelContracts", ("LNG", ""), "price"), "RAGNAROK_FuelContracts / LNG |  / price"),
    (Address("generators", (" a/b|c\\ ",), "p_nom"), "generators / \\ a\\/b\\|c\\\\\\  / p_nom"),
])
def test_an_address_is_read_as_it_is_written(address: Address, text: str) -> None:
    assert str(address) == text and module_register.parse(text) == address


@pytest.mark.parametrize("text", ["", "a / b / c / d", "a / b /", "a @ b @ c", "a @ ", " / b"])
def test_what_is_no_address_is_refused(text: str) -> None:
    with pytest.raises(AddressError):
        module_register.parse(text)


@pytest.mark.parametrize(("text", "kind"), [
    ("generators / Gas 1 / marginal_cost @ dear", "cell"), ("loads-p_set / L", "series"), ("carbonPrice", "setting"), ("RAGNAROK_Rolling", "sheet"),
])
def test_the_register_says_what_an_address_names(text: str, kind: str) -> None:
    assert module_register.kind_of(module_register.parse(text)) == kind


@pytest.mark.parametrize("text", ["no_sheet / a / b", "generators / Gas 1", "RAGNAROK_BuyTariffs / T / price", "loads-p_set / L / x", "RAGNAROK_Rolling / 1 / window"])
def test_an_address_that_does_not_fit_its_sheet_is_refused(text: str) -> None:
    with pytest.raises(AddressError):
        module_register.kind_of(module_register.parse(text))


def test_a_row_is_found_by_its_address() -> None:
    rows = [{"name": "LNG", "from_year": 2030.0, "price": 1}, {"name": "LNG", "from_year": None, "price": 2}]
    at = module_register.address_of("RAGNAROK_FuelContracts", rows[0], "price", case="c")
    assert str(at) == "RAGNAROK_FuelContracts / LNG | 2030 / price @ c" and module_register.row_at(at, rows) == 0
    assert module_register.row_at(module_register.address_of("RAGNAROK_FuelContracts", rows[1], "price"), rows) == 1
    assert module_register.row_at(Address("RAGNAROK_FuelContracts", ("x", ""), "price"), rows) is None
    with pytest.raises(AddressError, match="2 rows"):
        module_register.row_at(at, [rows[0], rows[0]])


@pytest.mark.switch_not_stated
def test_the_endpoint_hides_what_is_experimental() -> None:
    client, sid = TestClient(app), f"module-register-{uuid.uuid4().hex}"
    client.post("/api/session/model", json={"sessionId": sid, "model": {"buses": [{"name": "b"}]}})
    off = client.get("/api/module-register", params={"session_id": sid}).json()
    assert not any(item["experimental"] for item in _items(off)) and "RAGNAROK_BuySites" not in off["sheets"]
    assert "pollutants" not in {item["id"] for item in _items(off)} and "carbon" in {item["id"] for item in _items(off)}
    assert client.get("/api/module-register", params={"session_id": sid, "function": "market/fuel"}).status_code == 404
    client.put("/api/session/app-state", json={"sessionId": sid, "state": {experimental.SETTINGS_KEY: json.dumps({"showExperimental": True})}})
    on = client.get("/api/module-register", params={"session_id": sid, "function": "market/fuel"}).json()
    assert on["function"]["items"][0]["solves"][0]["id"] == "fuel-prices" and on["sheets"]["RAGNAROK_FuelContracts"]["key"] == ["name", "from_year"]
