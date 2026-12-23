import json
import os

import pytest

from project_coach import FRAMEWORKS, Coach, ProjectDefinition, QuestionSet, ScriptedPrompter
from project_coach.formspec import build, form_fields, initial_values, visible_fields
from project_coach.guided import SKIP_FORM, GuidedSession
from project_coach.models import SECTIONS, Constraint, ExecutionSettings, Intent, Parameter, Target
from project_coach.workspace import ProjectFileError, Workspace, find_projects, next_step


def test_forms_round_trip_every_item(demo):
    p = ProjectDefinition.load(demo)
    models = [i for s in SECTIONS for i in p.items(s)] + [p.intent, p.execution]
    for m in models:
        init = initial_values(type(m), m)
        again, errors = build(type(m), init, m, visible_fields(type(m), init, init))
        assert not errors and again == m


def test_form_errors_are_per_field():
    v = initial_values(Parameter) | {"name": "x", "bounds": ("1", "")}
    assert "bounds" in build(Parameter, v)[1]
    v["bounds"] = ("6", "4")
    assert "low < high" in build(Parameter, v)[1][""]
    v["bounds"] = ("a", "4")
    assert "bounds" in build(Parameter, v)[1]
    assert "name" in build(Parameter, v | {"name": "", "bounds": ("1", "2")})[1]
    assert "name" in build(Parameter, v | {"bounds": ("1", "2")}, taken=["x"])[1]


def test_irrelevant_fields_are_hidden_but_stored_values_are_not():
    init = initial_values(Target)
    assert "target_value" not in visible_fields(Target, init, init)
    assert "target_value" in visible_fields(Target, init | {"direction": "target"}, init)
    old = Target(name="t", target_value=1.0)
    init = initial_values(Target, old)
    assert "target_value" in visible_fields(Target, init, init)
    init = initial_values(Constraint)
    assert "expression" not in visible_fields(Constraint, init, init)


def test_list_entries_may_contain_commas():
    intent, _ = build(Intent, initial_values(Intent) | {"anti_goals": ["Fast, but unsafe", ""]})
    assert intent.anti_goals == ["Fast, but unsafe"]


def drive(session, choose=None, limit=80):
    """Answer everything with something plausible."""
    n = 0
    while session.question:
        q = session.question
        n += 1
        assert n < limit
        if q.kind == "text":
            session.answer(q.default or f"answer {n}")
        elif q.kind == "list":
            session.answer([f"idea {n}", "another, with comma"])
        elif q.kind == "confirm":
            session.answer(True)
        elif q.kind == "choice":
            keys = [k for k, _ in q.options]
            session.answer(keys[0])
        elif q.existing is not None:
            session.answer(q.existing)
        else:
            extra = {"bounds": (1, 2), "upper_bound": 3, "statement": "s", "applies_to": "outcome"}
            data = {"name": f"item_{n}", **(q.preset or {})}
            data.update({k: v for k, v in extra.items() if k in q.cls.model_fields and k not in data})
            session.answer(q.cls.model_validate(data | ({"applies_to": "outcome"} if q.cls is Constraint else {})))
    assert session.error is None and session.done


@pytest.mark.parametrize("key", list(FRAMEWORKS))
def test_every_framework_runs_backs_up_and_stops(demo, key):
    p = ProjectDefinition.load(demo)
    before = p.to_json()
    s = GuidedSession(p, key)
    drive(s)
    assert s.has_changes and s.result.refinements[-1] == s.record
    ProjectDefinition.model_validate_json(s.result.to_json())
    answers = len(s._answers)
    s.back()
    assert s.question and len(s._answers) == answers - 1 and s.draft is not None
    s.stop()
    # (stopping at a last optional form simply ends the framework, so don't look for "stopped early")
    assert s.done and s.has_changes and len(s._answers) == answers - 1
    while s.can_go_back:
        s.back()
    assert p.to_json() == before


@pytest.mark.parametrize("key", list(FRAMEWORKS))
def test_every_framework_copes_with_an_empty_project_and_blanks(key):
    s = GuidedSession(ProjectDefinition(), key)
    n = 0
    while s.question and n < 60:
        n += 1
        q = s.question
        s.answer({"text": "", "list": [], "confirm": False, "form": SKIP_FORM}.get(q.kind, q.default))
    assert s.done and s.error is None


def test_guided_session_matches_the_classic_prompter():
    """The same answers give the same project in both interfaces."""
    answers = ["Fast drone", "both", "Win races", "", "Kits sell", "Batteries", "", "", "", "Hold 50 m/s"]
    a = Coach(io=ScriptedPrompter([*answers, ""], echo=False))
    a.refine("ladder")
    s = GuidedSession(ProjectDefinition(), "ladder")
    for x in answers:
        s.answer(x)
    s.answer([])
    assert s.done
    assert s.record.qa == a.project.refinements[0].qa
    assert s.record.actions == a.project.refinements[0].actions


def test_broken_custom_framework_is_reported(monkeypatch):
    monkeypatch.setitem(FRAMEWORKS, "bad", QuestionSet("bad", "Bad", "", ["ok?", "{nope}"], section="targets"))
    p = ProjectDefinition()
    p.add("targets", name="t")
    s = GuidedSession(p, "bad")
    s.answer("fine")
    assert "KeyError" in s.error and not s.done and s.can_go_back


def test_workspace_merges_with_changes_made_elsewhere(demo):
    a, b = Workspace(demo), Workspace(demo)
    a.add("observables", SECTIONS["observables"](name="scale"))
    b.remove("targets", "speed")
    a.sync()
    assert "scale" in b.project.names("observables")
    assert "speed" not in a.project.names("targets")


def test_session_conflict_keeps_both(demo):
    a, b = Workspace(demo), Workspace(demo)
    s = GuidedSession(a.project, "premortem")
    drive(s)
    b.set_info("renamed", "")
    other = a.commit_session(s.result)
    assert other and Workspace(other).project.refinements[-1].framework == "Pre-mortem"
    assert Workspace(demo).project.name == "renamed" == a.project.name


def test_failed_change_leaves_everything_alone(demo):
    ws = Workspace(demo)
    before = demo.read_text()
    with pytest.raises(ValueError):
        ws.add("targets", Target(name="speed"))
    assert demo.read_text() == before and ws.project.to_json() == before
    demo.write_text("{ broken")
    os.utime(demo, (1, 1))
    with pytest.raises(ProjectFileError):
        ws.set_info("x", "")
    assert demo.read_text() == "{ broken"


def test_foreign_files_are_refused_not_overwritten(demo):
    old = demo.with_name("old.json")
    old.write_text(json.dumps({"project_name": "x", "targets": []}))
    with pytest.raises(ProjectFileError):
        Workspace(old)
    assert find_projects(".") and "old.json" not in [p.name for p in find_projects(".")]


def test_intent_history_survives_edits(demo):
    ws = Workspace(demo)
    n = len(ws.project.intent.history)
    new, _ = build(Intent, initial_values(Intent, ws.project.intent) | {"impact": "New"}, ws.project.intent)
    ws.set_intent(new)
    history = Workspace(demo).project.intent.history
    assert len(history) == n + 1 and history[-1].source == "edit"


def test_next_step_starts_with_intent():
    assert next_step(ProjectDefinition())[0] == "intent"
    assert {f.name for f in form_fields(ExecutionSettings)} == set(ExecutionSettings.model_fields)
