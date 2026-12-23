"""Browser interface (Streamlit). Start with ``python -m project_coach FILE --web``."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

import streamlit as st

# Streamlit runs this file as a script, so the package has to be importable first.
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from project_coach.formspec import build, form_fields, initial_values, visible_fields  # noqa: E402
from project_coach.frameworks import FRAMEWORKS  # noqa: E402
from project_coach.guided import SKIP_FORM, GuidedSession, describe_answer  # noqa: E402
from project_coach.models import SECTIONS, ExecutionSettings, Intent, ProjectDefinition  # noqa: E402
from project_coach.workspace import (  # noqa: E402
    INFO,
    ProjectFileError,
    Workspace,
    details,
    find_projects,
    next_step,
    statuses,
)

MARK = {
    "error": ":red[:material/error:]",
    "warning": ":orange[:material/warning:]",
    "empty": ":gray[:material/radio_button_unchecked:]",
    "ok": ":green[:material/check_circle:]",
}
ISSUE_MARK = {**MARK, "info": ":blue[:material/info:]"}
state = st.session_state


def md(text: Any) -> str:
    """User text, safe to put inside markdown."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|$~:<>])", r"\\\1", str(text)).replace("\n", "  \n")


# --------------------------------------------------------------------------- #
# State changes (used as callbacks, so they run before the page is redrawn)
# --------------------------------------------------------------------------- #
def go(page: str) -> None:
    state.page = page
    state.editing = None


def edit(target: Optional[tuple]) -> None:
    """Open a form: ("info",), ("intent",), ("execution",) or (section, item name or None)."""
    state.editing = target
    state.form_no = state.get("form_no", 0) + 1  # fresh widgets for every form opened


def start(key: str) -> None:
    state.wizard = GuidedSession(state.ws.project, key)


def open_file(path: str | Path) -> None:
    try:
        state.ws = Workspace(path)
    except ProjectFileError as exc:
        state.flash = ("error", str(exc))
        return
    state.wizard = None
    go("overview")


def open_typed() -> None:
    if state.new_path.strip():
        open_file(state.new_path.strip())


def change(operation, *args) -> bool:
    try:
        operation(*args)
    except (ProjectFileError, ValueError, KeyError) as exc:
        text = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
        state.flash = ("error", f"Not saved: {text}")
        return False
    state.editing = None
    state.flash = ("success", "Saved.")
    return True


def finish_session(result: Optional[ProjectDefinition]) -> None:
    if result is not None:
        other: list = []
        if not change(lambda: other.append(state.ws.commit_session(result))):
            return
        if other[0]:
            state.flash = (
                "warning",
                f"The project was changed elsewhere meanwhile, so this session was saved to {other[0].name}.",
            )
    state.wizard = None


# --------------------------------------------------------------------------- #
# Forms
# --------------------------------------------------------------------------- #
def model_form(cls, key: str, existing=None, preset=None, taken=None):
    """Draw the fields of ``cls``. Returns a function that validates them.

    Not an ``st.form``: some fields appear or disappear depending on others.
    """
    initial = initial_values(cls, existing, preset)
    specs = form_fields(cls)
    values = {s.name: state.get(f"{key}:{s.name}", initial[s.name]) for s in specs}
    visible = visible_fields(cls, values, initial)
    errors = state.get(f"{key}:errors", {})
    for s in specs:
        if s.name not in visible:
            continue
        k, v = f"{key}:{s.name}", initial[s.name]
        label = md(s.label) + (" *" if s.required else "")
        if s.kind == "bool":
            values[s.name] = st.checkbox(label, value=v, key=k, help=s.help)
        elif s.kind == "choice":
            values[s.name] = st.radio(label, s.choices, index=s.choices.index(v), key=k, horizontal=True)
        elif s.kind == "range":
            low, high = st.columns(2)
            values[s.name] = (
                low.text_input(f"{label}: low", v[0], key=k + ":low"),
                high.text_input(f"{label}: high", v[1], key=k + ":high"),
            )
        elif s.kind == "list":
            values[s.name] = st.text_area(label, "\n".join(v), key=k, height=100).splitlines()
        elif s.kind == "longtext":
            values[s.name] = st.text_area(label, v, key=k, height=80)
        elif s.name == "measured_by" and state.ws.project.observables:
            names = state.ws.project.names("observables")
            options = names if not v or v in names else [v, *names]
            values[s.name] = (
                st.selectbox(
                    label, options, index=options.index(v) if v else None, key=k,
                    accept_new_options=True, placeholder="Pick an observable or type something else",
                )
                or ""
            )
        else:
            values[s.name] = st.text_input(label, v, key=k)
        if s.kind != "bool" and s.help:
            st.caption(md(s.help))
        if s.name in errors:
            st.error(md(errors[s.name]))
    if errors.get(""):
        st.error(md(errors[""]))

    def submit():
        item, errs = build(cls, values, existing, visible, taken)
        state[f"{key}:errors"] = errs
        return item

    return submit


def edit_page() -> None:
    p: ProjectDefinition = state.ws.project
    target = state.editing
    key = f"form{state.form_no}"
    kind = target[0]
    if kind == "info":
        st.header("Project name and description")
        name = st.text_input("Project name", p.name, key=key + ":n")
        text = st.text_input("One-line description", p.description or "", key=key + ":d")
        save = lambda: change(state.ws.set_info, name, text)  # noqa: E731
    elif kind in ("intent", "execution"):
        cls = Intent if kind == "intent" else ExecutionSettings
        st.header(INFO[kind].title)
        submit = model_form(cls, key, existing=getattr(p, kind))
        operation = state.ws.set_intent if kind == "intent" else state.ws.set_execution

        def save():
            item = submit()
            return item is not None and change(operation, item)
    else:
        name = target[1]
        if name is not None and name not in p.names(kind):
            state.flash = ("warning", f"'{name}' no longer exists.")
            state.editing = None
            st.rerun()
        existing = p.get(kind, name) if name else None
        st.header(f"Edit {md(name)}" if name else f"New {INFO[kind].singular}")
        submit = model_form(SECTIONS[kind], key, existing, taken=[n for n in p.names(kind) if n != name])

        def save():
            item = submit()
            if item is None:
                return False
            return change(state.ws.replace, kind, name, item) if name else change(state.ws.add, kind, item)

    with st.container(horizontal=True):
        if st.button("Save", type="primary", key=key + ":save"):
            save()
            st.rerun()
        st.button("Cancel", on_click=edit, args=(None,), key=key + ":cancel")


# --------------------------------------------------------------------------- #
# Guided sessions
# --------------------------------------------------------------------------- #
def wizard_page() -> None:
    s: GuidedSession = state.wizard
    st.header(s.framework.name)
    st.caption(md(s.framework.blurb))
    for q, a in s.log:
        st.markdown(f":gray[{md(q.prompt)}]  \n{md(describe_answer(q, a))}")

    key = f"wizard{id(s)}:{s.revision}"
    q = s.question
    typed = submit = None
    with st.container(border=True):
        if s.error:
            st.error(md(f"This framework failed: {s.error}. Go back a step, or discard the session."))
        elif s.done:
            st.subheader("Finished")
            for m in s.closing_messages:
                st.markdown(md(m))
            if s.has_changes:
                for a in s.record.actions:
                    st.markdown(f"- {md(a)}")
        else:
            for m in q.messages:
                st.text(m)
            st.subheader(md(q.prompt), anchor=False)
            if q.help:
                st.caption(md(q.help))
            if q.kind == "text":
                first = s.draft if s.draft is not None else q.default or ""
                typed = st.text_area("Your answer", first, key=key, label_visibility="collapsed")
                typed = " ".join(typed.split())
            elif q.kind == "list":
                typed = st.text_area(
                    "One per line", "\n".join(s.draft or []), key=key, placeholder="One per line"
                ).splitlines()
            elif q.kind in ("choice", "confirm"):
                labels = dict(q.options) or {True: "Yes", False: "No"}
                current = s.draft if s.draft is not None else q.default
                keys = list(labels)
                typed = st.radio(
                    "Your choice", keys, index=keys.index(current) if current in keys else None,
                    format_func=lambda k: md(labels[k]), key=key, label_visibility="collapsed",
                )
            else:
                existing = s.draft if s.draft not in (None, SKIP_FORM) else q.existing
                submit = model_form(q.cls, key, existing, q.preset if existing is None else None, q.taken)

        with st.container(horizontal=True):
            if s.done:
                if st.button("Save to project" if s.has_changes else "Close", type="primary", key=key + ":save"):
                    finish_session(s.result if s.has_changes else None)
                    st.rerun()
            elif q is not None:
                if st.button(
                    "Continue", type="primary", key=key + ":go", disabled=submit is None and typed is None
                ):
                    value = submit() if submit else typed
                    if value is not None:
                        s.answer(value)
                    st.rerun()
                if q.kind == "form":
                    st.button("Skip this one", on_click=s.answer, args=(SKIP_FORM,), key=key + ":skip")
            st.button("Back", on_click=s.back, disabled=not s.can_go_back, key=key + ":back")

    with st.container(horizontal=True):
        if q is not None and st.button("Stop and keep my answers", key=key + ":stop"):
            if q.kind in ("text", "list") and typed and typed != q.default and any(t.strip() for t in typed):
                s.answer(typed)
            if not s.done:
                s.stop()
            if not s.error:
                finish_session(s.result if s.has_changes else None)
            st.rerun()
        with st.popover("Discard session"):
            st.write("None of these answers will be saved.")
            st.button("Discard", on_click=finish_session, args=(None,), key=key + ":discard")


def framework_list(keys) -> None:
    for k in keys:
        fw = FRAMEWORKS[k]
        with st.container(border=True):
            text, button = st.columns([5, 1], vertical_alignment="center")
            text.markdown(f"**{md(fw.name)}**  \n{md(fw.blurb)}")
            button.button("Start", key=f"start:{k}", on_click=start, args=(k,), width="stretch")


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def show_issues(section: str) -> None:
    for i in statuses(state.ws.project)[section].issues:
        st.markdown(f"{ISSUE_MARK[i.level]} {md(i.message)}")


def helpful_frameworks(section: str) -> None:
    keys = [k for k, fw in FRAMEWORKS.items() if section in fw.helps_with]
    if keys:
        st.subheader("Questions that help here")
        framework_list(keys)


def overview_page() -> None:
    p = state.ws.project
    st.header(md(p.name), anchor=False)
    st.markdown(md(p.description or "No description yet."))
    st.button("Edit name and description", on_click=edit, args=(("info",),))
    step = next_step(p)
    if step:
        section, message = step
        with st.container(border=True):
            st.markdown(f"**Next: {INFO[section].title}**  \n{md(message)}")
            st.button(f"Go to {INFO[section].title}", type="primary", on_click=go, args=(section,))
    else:
        st.success("Every section is filled in and free of problems.")
    sections = statuses(p)
    clear = sum(s.level == "ok" for s in sections.values())
    st.subheader("Ready to optimise" if p.check().ready else "Not ready to optimise yet")
    st.progress(clear / len(sections), f"{clear} of {len(sections)} sections are clear")
    for section, s in sections.items():
        if s.issues:
            st.markdown(f"**{INFO[section].title}**")
            show_issues(section)


def intent_page() -> None:
    i = state.ws.project.intent
    st.header("Intent")
    st.caption(INFO["intent"].question)
    for label, value, hint in (
        ("Objective", i.objective, "What exactly must be achieved?"),
        ("Impact", i.impact, "Why does it matter, and to whom?"),
        ("Success looks like", i.success_looks_like, "What is a genuinely good outcome, beyond the numbers?"),
        ("Stakeholders", "\n".join(i.stakeholders), "Who cares about the result?"),
        ("Anti-goals", "\n".join(i.anti_goals), "How could the numbers be hit while the spirit is missed?"),
    ):
        st.markdown(f"**{label}**  \n" + (md(value) if value else f":gray[{hint}]"))
    st.button("Edit", type="primary", on_click=edit, args=(("intent",),))
    helpful_frameworks("intent")
    if i.history:
        with st.expander("How it evolved"):
            for h in reversed(i.history):
                st.markdown(f":gray[{h.timestamp[:10]} {h.part} ({md(h.source)})]  \n{md(h.statement)}")


def execution_page() -> None:
    e = state.ws.project.execution
    st.header("Execution")
    st.caption(INFO["execution"].question)
    for f in form_fields(ExecutionSettings):
        v = getattr(e, f.name)
        st.markdown(f"**{f.label}:** {md(v) if v is not None else ':gray[not set]'}")
    st.button("Edit", type="primary", on_click=edit, args=(("execution",),))
    show_issues("execution")
    helpful_frameworks("execution")


def section_page(section: str) -> None:
    info, items = INFO[section], state.ws.project.items(section)
    st.header(info.title)
    st.caption(info.question)
    if not items:
        st.info(f"Nothing here yet, {info.example}")
    for item in items:
        with st.container(border=True):
            lines = [f"**{md(item.name)}**", md(details(section, item))]
            if item.description:
                lines.append(md(item.description))
            if item.measured_by:
                lines.append(f":gray[Measured by {md(item.measured_by)}]")
            st.markdown("  \n".join(x for x in lines if x))
            with st.container(horizontal=True):
                st.button("Edit", key=f"edit:{section}:{item.name}", on_click=edit, args=((section, item.name),))
                with st.popover("Delete"):
                    st.write(f"Delete {md(item.name)}?")
                    st.button(
                        "Yes, delete it", key=f"delete:{section}:{item.name}",
                        on_click=change, args=(state.ws.remove, section, item.name),
                    )
    st.button(f"Add {info.singular}", type="primary", on_click=edit, args=((section, None),))
    show_issues(section)
    helpful_frameworks(section)


def refine_page() -> None:
    p = state.ws.project
    st.header("Refine")
    st.caption("Guided questions that sharpen the definition. Answers are stored with the project.")
    framework_list(FRAMEWORKS)
    if p.notes:
        st.subheader("Notes")
        for n in p.notes:
            st.markdown(f"- {md(n)}")
    if p.refinements:
        st.subheader("Past sessions")
    for rec in reversed(p.refinements):
        with st.expander(f"{rec.timestamp[:10]}  {md(rec.framework)}"):
            for qa in rec.qa:
                st.markdown(f":gray[{md(qa.question)}]  \n{md(qa.answer)}")
            for a in rec.actions:
                st.markdown(f"- {md(a)}")


def export_page() -> None:
    p, stem = state.ws.project, state.ws.path.stem
    st.header("Export")
    st.caption(f"The project is saved in {md(state.ws.path)}")
    summary, spec, full = st.tabs(["Summary", "Optimiser spec", "Project JSON"])
    summary.code(p.summary(), language=None, wrap_lines=True)
    text = json.dumps(p.to_optimiser_spec(), indent=2)
    spec.download_button("Download optimiser spec", text, f"{stem}_spec.json", "application/json")
    spec.code(text, language="json")
    full.download_button("Download project", p.to_json(), f"{stem}.json", "application/json")
    full.code(p.to_json(), language="json")


# --------------------------------------------------------------------------- #
# Layout
# --------------------------------------------------------------------------- #
def file_picker() -> None:
    found = find_projects(".")
    for path in found:
        st.button(md(path.name), key=f"open:{path}", on_click=open_file, args=(path,), icon=":material/description:")
    st.text_input("Open or create a file", key="new_path", placeholder="my_project.json")
    st.button("Open", on_click=open_typed, key="open_typed")


def sidebar() -> None:
    busy = state.wizard is not None or state.editing is not None
    with st.sidebar:
        # Streamlit centres button labels; a navigation list reads better left-aligned
        st.html("<style>[class*='st-key-nav'] button, [class*='st-key-nav'] button > div {justify-content: flex-start}</style>")
        st.markdown(f"**{md(state.ws.project.name)}**  \n:gray[{md(state.ws.path.name)}]")
        if busy:
            st.caption("Finish or cancel what's open to move around.")
        sections = statuses(state.ws.project)

        def item(page: str, label: str) -> None:
            st.button(
                label, key=f"nav:{page}", on_click=go, args=(page,), disabled=busy, width="stretch",
                type="primary" if state.page == page else "tertiary",
            )

        item("overview", "Overview")
        for section, info in INFO.items():
            s = sections[section]
            count = "" if s.count is None else f" ({s.count})"
            mark = MARK[s.level] if state.page != section else ""
            item(section, f"{mark} {info.title}{count}")
        item("refine", "Refine")
        item("export", "Export")
        with st.popover("Open another project", disabled=busy):
            file_picker()


def main() -> None:
    st.set_page_config(page_title="Project definition coach", page_icon=":material/flag:")
    if "page" not in state:
        state.page, state.editing, state.wizard, state.ws = "overview", None, None, None
        if len(sys.argv) > 1:
            open_file(sys.argv[1])

    if state.ws is not None and not isinstance(state.ws, Workspace):
        # Under a plain `streamlit run`, editing the package reloads its classes and the
        # objects kept here become strangers to them. Everything is on disk: open it again.
        open_file(state.ws.path)

    if state.ws is not None:
        try:
            if state.ws.sync():
                st.toast("Reloaded: the file was changed elsewhere.")
        except ProjectFileError as exc:
            st.error(md(exc))
    flash = state.pop("flash", None)
    if flash:
        level, text = flash
        if level == "success":  # not a one-line conditional: Streamlit would print its value
            st.toast(md(text))
        else:
            getattr(st, level)(md(text))

    if state.ws is None:
        st.header("Project definition coach")
        st.write("Open a project, or type a new name to start one.")
        file_picker()
        return
    sidebar()
    if state.wizard is not None:
        wizard_page()
    elif state.editing is not None:
        edit_page()
    elif state.page in SECTIONS:
        section_page(state.page)
    else:
        {
            "overview": overview_page, "intent": intent_page, "execution": execution_page,
            "refine": refine_page, "export": export_page,
        }[state.page]()


main()
