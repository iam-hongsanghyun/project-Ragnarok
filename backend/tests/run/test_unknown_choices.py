"""A word that is none of the choices of an option is refused by the submission, the dry run and the worker with one message, and so is an overnight cost
without its rate. The options are those of the run-options reference: a new one with ``allowed`` is checked without a line here."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.required_inputs.choices import ELSEWHERE, unknown_choices
from backend.run.engine.results import run_pypsa
from backend.run.queue.options import reference
from backend.tests._function_checks import SID, Project, small

ANY_CASE = {e.path for e in reference.all_entries() if e.any_case}
CHOICES = {e.path: [str(w) for w in e.allowed] for e in reference.all_entries() if e.allowed and e.source != "unread" and e.path not in ELSEWHERE}


def holding(path: str, word: Any) -> dict[str, Any]:
    """``{options, scenario}`` with this one word, every block on the way switched on."""
    root, *names = path.split(".")
    out: dict[str, Any] = {"options": {}, "scenario": {}}
    at = out[root]
    for name in names[:-1]:
        row: dict[str, Any] = {"enabled": True}
        at[name.removesuffix("[]")] = [row] if name.endswith("[]") else row
        at = row
    at[names[-1]] = word
    return out


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    return Project(tmp_path, monkeypatch)


@pytest.mark.parametrize("path", CHOICES)
def test_an_unknown_word_is_refused_with_the_ones_it_may_be(project: Project, path: str) -> None:
    case = holding(path, "nonsense")
    said = unknown_choices(**case)
    assert len(said) == 1 and f"is 'nonsense', which is not one of {', '.join(CHOICES[path])}. Choose one" in said[0]
    project.open(small())
    for dry in (False, True):
        answer = project.client.post("/api/queue", json={"sessionId": SID, "dryRun": dry, **case})
        assert answer.status_code == 400 and said[0] in answer.json()["detail"], answer.text
    assert project.sent == []
    with pytest.raises(HTTPException) as worker:
        run_pypsa(small(), case["scenario"], case["options"])
    assert said[0] in str(worker.value.detail)


@pytest.mark.parametrize("path", CHOICES)
def test_every_choice_is_taken(path: str) -> None:
    assert [unknown_choices(**holding(path, w)) for w in CHOICES[path]] == [[]] * len(CHOICES[path])
    assert bool(unknown_choices(**holding(path, CHOICES[path][0].upper()))) == (path not in ANY_CASE and CHOICES[path][0].upper() != CHOICES[path][0])


def test_a_block_that_is_switched_off_is_not_read() -> None:
    assert unknown_choices({"merchantConfig": {"priceSource": "market"}, "ppaConfig": {"enabled": False, "structure": "swap"}}, {"constraints": [{"metric": "co2"}]}) == []


def test_an_overnight_cost_without_its_rate_is_refused_alike(project: Project) -> None:
    model = small(overnight_cost=1000.0, lifetime=20)
    project.open(model)
    said = project.refusal()
    assert "1 Generator row(s) carry an overnight_cost but no discount_rate (g)" in said
    with pytest.raises(HTTPException) as worker:
        run_pypsa(model, {}, {})
    assert str(worker.value.detail) in said
    project.open(small(overnight_cost=1000.0, lifetime=20, discount_rate=0.05))
    assert project.submit().status_code == 200


def test_the_check_of_a_run_reports_the_word_too(project: Project) -> None:
    project.open(small())
    case = holding("options.rollingConfig.window", "week")
    report = project.client.post("/api/validate", json={"sessionId": SID, **case}).json()
    assert report["valid"] is False and unknown_choices(**case)[0] in report["errors"]
