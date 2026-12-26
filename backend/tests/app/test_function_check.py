"""Every function turns on, is connected, and gives its numbers back: the check of :mod:`backend.tests._function_check` as a test.

``RAGNAROK_FUNCTION_CHECK_OUT`` names the file for the result; without it the result goes to a temporary folder. Two results are compared with
``python -m backend.tests._function_check compare before.tsv after.tsv``.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend.tests import _function_check as check
from backend.tests import _function_imports as imports
from backend.tests import _function_screen as screen

#: Bugs of the app that are known and not repaired yet: ``(step, kind, item)`` and what its text must say.
KNOWN: dict[tuple[str, str, str], str] = {}


@pytest.fixture(scope="module")
def rows(tmp_path_factory: pytest.TempPathFactory) -> list[check.Row]:
    out = os.environ.get(check.OUT_VARIABLE)
    return check.run(Path(out).resolve() if out else tmp_path_factory.mktemp("function-check") / "result.tsv")


def test_no_function_is_broken(rows: list[check.Row]) -> None:
    wrong = [f"{r.function}: {' '.join(r.key)}: {r.detail} {r.where}" for r in rows
             if r.status == "bug" and r.kind != "function" and not (r.key in KNOWN and r.detail.startswith("1 ") and KNOWN[r.key] in r.where)]
    assert wrong == []


def test_every_function_of_the_tree_has_its_lines(rows: list[check.Row]) -> None:
    lines = {(r.function, r.step): r for r in rows if r.kind == "function"}
    names = check.Functions().names
    assert len(names) > 1
    assert [(n, s) for n in names for s in ("on", "connected", "numbers") if (n, s) not in lines] == []
    assert [n for n in names if lines[n, "numbers"].status in ("none", "bug") and "no reason stated" in lines[n, "numbers"].detail] == [], "say in NO_NUMBERS why it has no number check"


def test_two_results_are_compared_by_what_changed(tmp_path: Path) -> None:
    row = check.Row("run/queue", "connected", "route", "GET /api/queue", "ok", "200", "a.py:1")
    before, after = tmp_path / "a.tsv", tmp_path / "b.tsv"
    check.write(before, [row, check.Row("app/session", "on", "tool", "old", "ok")], {"route GET /api/queue": {"items": [1]}})
    check.write(after, [check.Row("run/queue", "connected", "route", "GET /api/queue", "bug", "500", "b.py:9")], {"route GET /api/queue": {"items": [2]}})
    assert check.compare(before, before) == []
    text = "\n".join(check.compare(before, after))
    assert "gone: on tool old" in text and "ok -> bug" in text and "items[0]: 1 -> 2" in text
    assert "b.py:9" not in text, "the file of a finding moves and is not a difference"


def test_the_menu_is_read_whole() -> None:
    """The screen is read as text: a menu written in another way must not make its rows disappear."""
    menus = screen.menus()
    assert {m.file for m in menus} == set(check.SCREEN.rglob("menu.tsx"))
    assert all(f"folder: '{m.file.parent.relative_to(check.SCREEN).as_posix()}'" in screen.text(m.file) for m in menus)
    assert all(i.id and i.label for m in menus for i in m.items)
    tabs, sections, ended = screen.old_places()
    assert (len(tabs), len(sections), sorted(ended)) == (18, 46, ["market", "postanalysis"]), "what an old project may name does not change"
    assert set(sections) <= {i.id for m in menus for i in m.items}


def test_an_import_that_leads_nowhere_is_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "backend/part").mkdir(parents=True)
    (tmp_path / "backend/part/here.py").write_text("def there() -> None: ...\n", encoding="utf-8")
    user = tmp_path / "backend/part/user.py"
    user.write_text('def f():\n    from .here import there, gone\n    from ..away import x\n    return ["-m", "backend.part.here", "backend.part.moved"]\n', encoding="utf-8")
    monkeypatch.setattr(imports, "REPO_ROOT", tmp_path)
    assert imports.lost(user) == [(2, "backend.part.here.gone"), (3, "backend.away"), (4, "backend.part.moved")]


def test_a_part_that_stops_is_a_finding_and_not_the_end(tmp_path: Path) -> None:
    done = check._start("no-such-part", tmp_path / "x")
    row = check.Row(**done.check()["rows"][0])
    assert row.status == "bug" and "the part x " in row.item and "KeyError" in row.detail


def test_nothing_is_written_into_the_checkout(tmp_path: Path) -> None:
    """The keys of the user and ``backend/.env`` are in the checkout; the check has its own."""
    code = ("import sys; from pathlib import Path; from backend.tests import _function_check as c; part = c.Part('x', Path(sys.argv[1]))\n"
            "from backend.env_file import ENV_FILE; assert ENV_FILE.parent == Path(sys.argv[1])\n"
            "assert part.client.put('/api/import/secrets/eia_key', json={'value': 'x'}).status_code == 200\n"
            "assert (Path(sys.argv[1]) / 'secrets.json').is_file()\n"
            "try:\n    open(c.REPO_ROOT / 'written-by-the-check', 'w')\nexcept OSError as exc:\n    print(exc)\n")
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(tmp_path)], cwd=check.REPO_ROOT, env=check.environment(tmp_path), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "write stopped" in done.stdout
    assert not (check.REPO_ROOT / "written-by-the-check").exists()
