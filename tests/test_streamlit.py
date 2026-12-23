import ast
import sys

import pytest
from streamlit.testing.v1 import AppTest

from conftest import ROOT
from project_coach import ProjectDefinition

PAGES = ["overview", "intent", "targets", "constraints", "parameters", "observables",
         "environment", "uncertainties", "execution", "refine", "export"]


@pytest.fixture
def app(demo, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["app", str(demo)])
    return run(AppTest.from_file(str(ROOT / "project_coach" / "streamlit_app.py"), default_timeout=20))


def run(at):
    at.run()
    assert not at.exception, at.exception
    return at


def click(at, label):
    next(b for b in at.button if b.label == label).click()
    return run(at)


def field(at, kind, name):
    return next(w for w in getattr(at, kind) if w.key and w.key.endswith(":" + name))


def test_every_page_draws(app):
    for page in PAGES:
        app.button(key=f"nav:{page}").click()
        run(app)


def test_add_edit_delete(app, demo):
    app.button(key="nav:parameters").click()
    run(app)
    click(app, "Add parameter")
    field(app, "text_input", "name").input("wing span")
    click(app, "Save")
    assert app.error, "missing bounds must not be accepted"
    field(app, "text_input", "low").input("1")
    field(app, "text_input", "high").input("2")
    click(app, "Save")
    assert ProjectDefinition.load(demo).get("parameters", "wing_span").bounds == (1, 2)
    app.button(key="edit:parameters:wing_span").click()
    run(app)
    field(app, "text_input", "high").input("9")
    click(app, "Save")
    assert ProjectDefinition.load(demo).get("parameters", "wing_span").bounds == (1, 9)
    app.button(key="delete:parameters:wing_span").click()
    run(app)
    assert "wing_span" not in ProjectDefinition.load(demo).names("parameters")


def test_fields_follow_the_kind(app):
    app.button(key="nav:parameters").click()
    run(app)
    click(app, "Add parameter")
    assert not [w for w in app.text_area if w.key.endswith(":choices")]
    field(app, "radio", "kind").set_value("categorical")
    run(app)
    assert field(app, "text_area", "choices") is not None
    assert not [w for w in app.text_input if w.key.endswith(":low")]


def test_guided_session(app, demo):
    app.button(key="nav:refine").click()
    run(app)
    app.button(key="start:premortem").click()
    run(app)
    app.text_area[0].input("Cold $5 weather\nLate parts")
    click(app, "Continue")
    click(app, "Back")
    assert app.text_area[0].value == "Cold $5 weather\nLate parts"
    click(app, "Continue")
    app.radio[0].set_value("uncertainties")
    run(app)
    click(app, "Continue")
    click(app, "Continue")  # the pre-filled form is valid as it is
    assert app.radio[0].value is None, "skipping must be deliberate"
    app.radio[0].set_value("skip")
    run(app)
    click(app, "Continue")
    click(app, "Save to project")
    saved = ProjectDefinition.load(demo)
    assert "cold_5_weather" in saved.names("uncertainties")
    assert saved.refinements[-1].framework == "Pre-mortem"


def test_stop_keeps_typed_answer(app, demo):
    app.button(key="nav:refine").click()
    run(app)
    app.button(key="start:smart").click()
    run(app)
    app.radio[0].set_value("speed")
    click(app, "Continue")
    app.text_area[0].input("half typed")
    click(app, "Stop and keep my answers")
    assert ProjectDefinition.load(demo).refinements[-1].qa[-1].answer == "half typed"


def test_intent_edit_keeps_history(app, demo):
    n = len(ProjectDefinition.load(demo).intent.history)
    app.button(key="nav:intent").click()
    run(app)
    click(app, "Edit")
    field(app, "text_area", "impact").input("Changed")
    click(app, "Save")
    assert len(ProjectDefinition.load(demo).intent.history) == n + 1


def test_survives_a_module_reload(app, demo):
    """What Streamlit's file watcher does when the package is edited."""
    old = {k: sys.modules.pop(k) for k in list(sys.modules) if k.startswith("project_coach")}
    try:
        run(app)
        app.button(key="nav:observables").click()
        run(app)
        click(app, "Add observable")
        field(app, "text_input", "name").input("scale")
        click(app, "Save")
        assert "scale" in ProjectDefinition.load(demo).names("observables")
    finally:
        sys.modules.update(old)


def test_start_without_a_file(demo, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["app"])
    at = run(AppTest.from_file(str(ROOT / "project_coach" / "streamlit_app.py"), default_timeout=20))
    at.text_input(key="new_path").input("fresh")
    at.button(key="open_typed").click()
    run(at)
    assert at.session_state.ws.path.name == "fresh.json"


def test_no_bare_expressions():
    """Streamlit prints the value of any statement that is an expression but not a plain call."""
    tree = ast.parse((ROOT / "project_coach" / "streamlit_app.py").read_text())
    bare = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Expr) and not isinstance(n.value, (ast.Call, ast.Constant))]
    assert not bare
