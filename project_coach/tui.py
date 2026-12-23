"""Terminal interface (Textual). Start with ``python -m project_coach FILE``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.content import Content
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.suggester import SuggestFromList
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    OptionList,
    RadioButton,
    RadioSet,
    Static,
    TextArea,
)
from textual.widgets.option_list import Option

from .formspec import FormField, build, form_fields, initial_values, visible_fields
from .frameworks import FRAMEWORKS
from .guided import SKIP_FORM, GuidedSession, Question, describe_answer
from .models import SECTIONS, ExecutionSettings, Intent, ProjectDefinition
from .workspace import INFO, ProjectFileError, Workspace, details, find_projects, next_step, statuses

MARK = {"error": ("✗", "bold red"), "warning": ("!", "bold yellow"), "empty": ("·", "dim"), "ok": ("✓", "bold green")}
ISSUE_MARK = {"error": ("✗", "bold red"), "warning": ("!", "bold yellow"), "info": ("i", "cyan")}


def plain(text: Any, **kw) -> Static:
    """A Static that never interprets user text (units like [m/s]) as markup."""
    return Static(text if isinstance(text, Text) else str(text), markup=False, **kw)


# --------------------------------------------------------------------------- #
# Forms
# --------------------------------------------------------------------------- #
class LongText(TextArea):
    """Wrapping text box. With ``submit_on_enter``, Enter submits instead of adding a line."""

    class Submitted(Message):
        pass

    def __init__(self, text: str = "", submit_on_enter: bool = False, **kw):
        super().__init__(text, tab_behavior="focus", soft_wrap=True, **kw)
        self.submit_on_enter = submit_on_enter

    async def _on_key(self, event) -> None:
        if self.submit_on_enter and event.key == "enter":
            event.stop()
            event.prevent_default()
            self.post_message(self.Submitted())
            return
        await super()._on_key(event)


class FieldRow(Vertical):
    """One form field: label, widget, help, error."""

    class Changed(Message):
        pass

    def __init__(self, spec: FormField, value: Any, suggestions: list[str]):
        super().__init__(classes="field")
        self.spec, self.initial, self.suggestions = spec, value, suggestions

    def compose(self) -> ComposeResult:
        s, v = self.spec, self.initial
        if s.kind != "bool":
            yield Label(s.label + (" *" if s.required else ""), classes="field-label", markup=False)
        if s.kind == "bool":
            yield Checkbox(s.label, value=v)
        elif s.kind == "choice":
            with RadioSet():
                for c in s.choices:
                    yield RadioButton(c, value=c == v)
        elif s.kind == "range":
            with Horizontal(classes="range"):
                yield Input(v[0], placeholder="low", classes="low")
                yield Label("to")
                yield Input(v[1], placeholder="high", classes="high")
        elif s.kind == "list":
            yield LongText("\n".join(v))
        elif s.kind == "longtext":
            yield LongText(v)
        else:
            yield Input(v, suggester=SuggestFromList(self.suggestions, case_sensitive=False) if self.suggestions else None)
        help_ = s.help
        if self.suggestions:
            help_ += f" Observables: {', '.join(self.suggestions)} (→ completes)."
        yield plain(help_, classes="help")
        yield plain("", classes="error")

    @property
    def value(self) -> Any:
        k = self.spec.kind
        if k == "bool":
            return self.query_one(Checkbox).value
        if k == "choice":
            i = self.query_one(RadioSet).pressed_index
            return self.spec.choices[i] if i >= 0 else self.spec.default
        if k == "range":
            return self.query_one(".low", Input).value, self.query_one(".high", Input).value
        if k == "list":
            return self.query_one(TextArea).text.splitlines()
        if k == "longtext":
            return self.query_one(TextArea).text
        return self.query_one(Input).value

    def show_error(self, text: str) -> None:
        self.query_one(".error", Static).update(text)
        self.set_class(bool(text), "has-error")

    def on_descendant_focus(self) -> None:
        self.call_after_refresh(self.scroll_visible, animate=False)  # keep the label in view too

    def on_radio_set_changed(self) -> None:
        self.post_message(self.Changed())


class ModelForm(Vertical):
    """All the fields of a model."""

    def __init__(
        self,
        cls: type[BaseModel],
        existing: BaseModel | None = None,
        preset: dict | None = None,
        taken: list[str] | None = None,
        observables: list[str] | None = None,
    ):
        super().__init__(classes="form")
        self.cls, self.existing, self.taken = cls, existing, taken or []
        self.initial = initial_values(cls, existing, preset)
        self.observables = observables or []

    def compose(self) -> ComposeResult:
        for spec in form_fields(self.cls):
            yield FieldRow(spec, self.initial[spec.name], self.observables if spec.name == "measured_by" else [])
        yield plain("", id="form-error", classes="error")

    def on_mount(self) -> None:
        self._update_visibility()

    @property
    def rows(self) -> list[FieldRow]:
        return list(self.query(FieldRow))

    @property
    def values(self) -> dict[str, Any]:
        return {r.spec.name: r.value for r in self.rows}

    @on(FieldRow.Changed)
    def _update_visibility(self) -> None:
        visible = visible_fields(self.cls, self.values, self.initial)
        for r in self.rows:
            r.display = r.spec.name in visible

    @property
    def dirty(self) -> bool:
        return self.values != self.initial

    def focus_first(self) -> None:
        for w in self.query("Input, TextArea"):
            w.focus(scroll_visible=False)  # already at the top; scrolling would hide its label
            break

    def submit(self) -> Optional[BaseModel]:
        """The validated model, or None after showing what is wrong."""
        shown = {r.spec.name for r in self.rows if r.display}
        item, errors = build(self.cls, self.values, self.existing, shown, self.taken)
        for r in self.rows:
            r.show_error(errors.get(r.spec.name, ""))
        self.query_one("#form-error", Static).update(errors.get("", ""))
        if errors:
            bad = next((r for r in self.rows if r.spec.name in errors), None)
            if bad:
                bad.query("Input, TextArea, RadioSet, Checkbox").first().focus()
                bad.scroll_visible()
            else:
                self.query_one("#form-error").scroll_visible()
        return item


class Choice(ModalScreen[Optional[str]]):
    """A question with a few buttons. Escape returns None."""

    BINDINGS = [("escape", "dismiss(None)", "Cancel")]

    def __init__(self, text: str, buttons: list[tuple[str, str, str]]):  # (key, label, variant)
        super().__init__()
        self.text, self.buttons = text, buttons

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small"):
            yield plain(self.text)
            with Horizontal(classes="buttons"):
                for key, label, variant in self.buttons:
                    yield Button(label, id=key, variant=variant)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id)


class FormScreen(ModalScreen[Optional[BaseModel]]):
    AUTO_FOCUS = ""  # the form focuses its first field itself, without scrolling its label away
    BINDINGS = [
        Binding("ctrl+s", "save", "Save", priority=True),
        Binding("escape", "cancel", "Cancel"),
    ]

    def __init__(self, title: str, form: ModelForm):
        super().__init__()
        self.heading, self.form = title, form

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield plain(self.heading, classes="title")
            with VerticalScroll(can_focus=False):
                yield self.form
            with Horizontal(classes="buttons"):
                yield Button("Save (ctrl+s)", variant="primary", id="save")
                yield Button("Cancel (esc)", id="cancel")

    def on_mount(self) -> None:
        self.form.focus_first()

    @on(Button.Pressed, "#save")
    def action_save(self) -> None:
        item = self.form.submit()
        if item is not None:
            self.dismiss(item)

    @on(Button.Pressed, "#cancel")
    @work
    async def action_cancel(self) -> None:
        if self.form.dirty:
            choice = await self.app.push_screen_wait(
                Choice("Discard what you typed?", [("keep", "Keep editing", "primary"), ("discard", "Discard", "error")])
            )
            if choice != "discard":
                return
        self.dismiss(None)


# --------------------------------------------------------------------------- #
# Guided sessions (question frameworks)
# --------------------------------------------------------------------------- #
class WizardScreen(Screen[Optional[ProjectDefinition]]):
    """Runs a framework. Returns the changed project, or None if nothing is to be saved."""

    BINDINGS = [
        Binding("ctrl+s", "submit", "Continue", priority=True),
        Binding("ctrl+b", "back", "Back", priority=True),
        Binding("escape", "leave", "Stop"),
    ]

    def __init__(self, session: GuidedSession):
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        yield Header()
        fw = self.session.framework
        yield plain(Text.assemble((fw.name, "bold"), "\n", (fw.blurb, "dim")), id="wizard-head")
        yield VerticalScroll(id="wizard-body", can_focus=False)
        yield Footer()

    async def on_mount(self) -> None:
        await self.show_step()

    # ---- drawing ---------------------------------------------------------- #
    async def show_step(self) -> None:
        body = self.query_one("#wizard-body", VerticalScroll)
        s = self.session
        await body.remove_children()
        widgets: list = []
        for q, a in s.log:
            widgets.append(plain(Text.assemble((q.prompt, "dim"), "\n", "  " + describe_answer(q, a)), classes="past"))
        if s.error:
            widgets.append(plain(f"This framework failed: {s.error}\nPress ctrl+b to go back a step, or escape to stop.", classes="error"))
        elif s.done:
            widgets += self._done_widgets()
        else:
            widgets.append(Vertical(*self._question_widgets(s.question), id="question"))
        await body.mount(*widgets)
        self._focus_answer()
        self.refresh_bindings()
        self.call_after_refresh(self._scroll_to_question)

    def _scroll_to_question(self) -> None:
        for w in self.query("#question"):
            w.scroll_visible(animate=False, top=True)

    def _done_widgets(self) -> list:
        s = self.session
        lines = Text("Finished.\n", style="bold")
        for m in s.closing_messages:
            lines.append(m + "\n", style="not bold")
        if s.has_changes and s.record.actions:
            lines.append("\nChanges to the project:\n")
            for a in s.record.actions:
                lines.append(f"  • {a}\n", style="not bold")
        label = "Save to project (ctrl+s)" if s.has_changes else "Close (ctrl+s)"
        return [
            Vertical(
                plain(lines),
                Horizontal(
                    Button(label, id="continue", variant="primary"),
                    Button("Back (ctrl+b)", id="back", disabled=not s.can_go_back),
                    classes="buttons",
                ),
                id="question",
            )
        ]

    def _question_widgets(self, q: Question) -> list:
        draft = self.session.draft
        out: list = [plain(m, classes="message") for m in q.messages]
        out.append(plain(q.prompt, classes="prompt"))
        if q.help:
            out.append(plain(q.help, classes="help"))
        hint = ""
        if q.kind == "text":
            out.append(LongText(draft if draft is not None else q.default or "", submit_on_enter=True, id="answer"))
            hint = "Enter continues."
        elif q.kind == "list":
            out.append(LongText("\n".join(draft or []), id="answer"))
            hint = "One per line. ctrl+s continues."
        elif q.kind in ("choice", "confirm"):
            opts = q.options or [(True, "Yes"), (False, "No")]
            out.append(OptionList(*(Option(Text(label)) for _, label in opts), id="answer"))
            keys = [k for k, _ in opts]
            current = draft if draft is not None else q.default
            out[-1].highlighted = keys.index(current) if current in keys else 0
            hint = "Arrow keys and Enter."
        else:
            existing = draft if draft not in (None, SKIP_FORM) else q.existing
            out.append(
                ModelForm(q.cls, existing, q.preset if existing is None else None, q.taken,
                          self.session.result.names("observables"))
            )
            hint = "ctrl+s saves the form."
        buttons = [Button("Continue", id="continue", variant="primary")]
        if q.kind == "form":
            buttons.append(Button("Skip this one", id="skip"))
        buttons.append(Button("Back", id="back", disabled=not self.session.can_go_back))
        out += [plain(hint, classes="help"), Horizontal(*buttons, classes="buttons")]
        return out

    def _focus_answer(self) -> None:
        forms = self.query(ModelForm)
        if forms:
            forms.first().focus_first()
            return
        for w in self.query("#answer, #continue"):
            w.focus()
            if isinstance(w, TextArea):
                w.move_cursor(w.document.end)
            break

    # ---- answering -------------------------------------------------------- #
    def _current(self) -> Any:
        """The answer now on screen; None if a form doesn't validate yet."""
        q = self.session.question
        if q.kind == "form":
            return self.query_one(ModelForm).submit()
        w = self.query_one("#answer")
        if q.kind == "text":
            return " ".join(w.text.split())
        if q.kind == "list":
            return w.text.splitlines()
        i = w.highlighted or 0
        return q.options[i][0] if q.kind == "choice" else i == 0

    @on(LongText.Submitted)
    @on(OptionList.OptionSelected)
    @on(Button.Pressed, "#continue")
    async def action_submit(self) -> None:
        s = self.session
        if s.done:
            self.dismiss(s.result if s.has_changes else None)
            return
        if s.question is None:
            return
        value = self._current()
        if value is not None:
            s.answer(value)
            await self.show_step()

    @on(Button.Pressed, "#skip")
    async def skip(self) -> None:
        self.session.answer(SKIP_FORM)
        await self.show_step()

    @on(Button.Pressed, "#back")
    async def action_back(self) -> None:
        if self.session.can_go_back:
            self.session.back()
            await self.show_step()

    @work
    async def action_leave(self) -> None:
        s = self.session
        q = s.question
        typed = None
        if q is not None and q.kind in ("text", "list"):
            value = self._current()
            blank = not (value if q.kind == "text" else [v for v in value if v.strip()])
            typed = value if not blank and value != q.default else None
        if not s.can_go_back and typed is None:
            self.dismiss(None)
            return
        choice = await self.app.push_screen_wait(
            Choice(
                "Stop here?",
                [("save", "Keep my answers", "primary"), ("discard", "Discard them", "error"), ("stay", "Carry on", "default")],
            )
        )
        if choice == "discard":
            self.dismiss(None)
        elif choice == "save":
            if typed is not None:
                s.answer(typed)
            if not s.done:
                s.stop()
            if s.error:
                await self.show_step()
                return
            self.dismiss(s.result if s.has_changes else None)


# --------------------------------------------------------------------------- #
# Opening files
# --------------------------------------------------------------------------- #
class OpenScreen(ModalScreen[Optional[Workspace]]):
    BINDINGS = [("escape", "dismiss(None)", "Cancel")]

    def compose(self) -> ComposeResult:
        self.found = find_projects(".")
        with Vertical(classes="dialog"):
            yield plain("Open or start a project", classes="title")
            if self.found:
                yield Label("Projects in this folder")
                yield OptionList(*(Option(Text(p.name)) for p in self.found), id="found")
            yield Label("Or type a file name (a new name starts a new project)")
            yield Input(placeholder="my_project.json", id="path")
            yield plain("", classes="error")

    def _open(self, path: str | Path) -> None:
        try:
            self.dismiss(Workspace(path))
        except ProjectFileError as exc:
            self.query_one(".error", Static).update(str(exc))

    @on(OptionList.OptionSelected)
    def pick(self, event: OptionList.OptionSelected) -> None:
        self._open(self.found[event.option_index])

    @on(Input.Submitted)
    def typed(self, event: Input.Submitted) -> None:
        if event.value.strip():
            self._open(event.value.strip())


# --------------------------------------------------------------------------- #
# The application
# --------------------------------------------------------------------------- #
PAGES = ["overview", *INFO, "refine", "export"]


class CoachApp(App[None]):
    TITLE = "Project definition coach"
    CSS_PATH = "tui.tcss"
    BINDINGS = [
        Binding("a", "add", "Add"),
        Binding("e", "edit", "Edit"),
        Binding("d", "delete", "Delete"),
        Binding("r", "refine", "Refine"),
        Binding("n", "next", "Next step"),
        Binding("o", "open", "Open"),
        Binding("q", "leave_app", "Quit"),
    ]

    page = "overview"

    def __init__(self, path: str | Path | None = None):
        super().__init__()
        self.ws: Optional[Workspace] = Workspace(path) if path else None

    def format_title(self, title: str, sub_title: str) -> Content:
        """The top bar: the project's name stands out, not the application's."""
        if self.ws is None:
            return Content.styled(title, "bold")
        return Content.assemble(title, "  |  ", (self.project.name, "bold"), f"  |  {self.ws.path.name}")

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(id="nav")
            yield VerticalScroll(id="page")
        yield Footer()

    async def on_mount(self) -> None:
        self.set_interval(2, self._pick_up_changes)
        if self.ws:
            await self.redraw()
            self.query_one("#nav").focus()
        else:
            self.action_open()

    @property
    def project(self) -> ProjectDefinition:
        return self.ws.project

    # ---- drawing ---------------------------------------------------------- #
    async def redraw(self) -> None:
        """Rebuild navigation and page from the project."""
        if self.ws is None:
            return
        self.sub_title = f"{self.project.name}  ({self.ws.path.name})"
        self._draw_nav()
        page = self.query_one("#page", VerticalScroll)
        had_focus = self.focused is not None and page in self.focused.ancestors_with_self
        row = next((t.cursor_row for t in page.query(DataTable)), 0)
        with self.batch_update():
            await page.remove_children()
            await page.mount(*self._page_widgets())
        page.scroll_home(animate=False)
        for table in page.query(DataTable):
            table.move_cursor(row=min(row, table.row_count - 1))
        if had_focus:
            target = next(iter(page.query("DataTable, OptionList, Button")), self.query_one("#nav"))
            target.focus()
        self.refresh_bindings()

    def _draw_nav(self) -> None:
        nav = self.query_one("#nav", OptionList)
        st = statuses(self.project)
        options: list = [Option("  Overview", id="overview"), None]
        for s, info in INFO.items():
            mark, style = MARK[st[s].level]
            count = "" if st[s].count is None else str(st[s].count)
            options.append(
                Option(Text.assemble((mark, style), f" {info.title:<12}", (f"{count:>2} ", "bold"), (info.pillar, "dim")), id=s)
            )
        options += [None, Option("  Refine", id="refine"), Option("  Export", id="export")]
        with self.prevent(OptionList.OptionHighlighted):
            nav.clear_options()
            nav.add_options(options)
            nav.highlighted = nav.get_option_index(self.page)

    def _page_widgets(self) -> list:
        if self.page == "overview":
            return self._overview()
        if self.page == "intent":
            return self._intent()
        if self.page == "execution":
            return self._execution()
        if self.page == "refine":
            return self._refine()
        if self.page == "export":
            return self._export()
        return self._section(self.page)

    def _issues(self, section: str) -> list:
        text = Text()
        for i in statuses(self.project)[section].issues:
            mark, style = ISSUE_MARK[i.level]
            text.append(f"{mark} ", style=style).append(i.message + "\n")
        return [plain(text, classes="issues")] if text else []

    def _framework_buttons(self, section: str) -> list:
        keys = [k for k, fw in FRAMEWORKS.items() if section in fw.helps_with]
        if not keys:
            return []
        return [
            Label("Questions that help here", classes="subtitle"),
            OptionList(*self._framework_options(keys), classes="frameworks"),
        ]

    @staticmethod
    def _framework_options(keys) -> list[Option]:
        return [Option(Text.assemble((FRAMEWORKS[k].name, "bold"), "\n", (FRAMEWORKS[k].blurb, "dim")), id=k) for k in keys]

    def _overview(self) -> list:
        p = self.project
        st = statuses(p)
        clear = sum(s.level == "ok" for s in st.values())
        out: list = [plain(p.name, classes="title"), plain(p.description or "No description yet (press e to add one).", classes="lead")]
        step = next_step(p)
        if step:
            section, message = step
            out.append(
                Vertical(
                    plain(Text.assemble(("Next: ", "bold"), (INFO[section].title, "bold"), "\n", message)),
                    Button(f"Go to {INFO[section].title} (n)", id="go-next", variant="primary"),
                    classes="card",
                )
            )
        else:
            out.append(plain("Every section is filled in and free of problems.", classes="card"))
        ready = "Ready to optimise" if p.check().ready else "Not ready to optimise yet"
        out.append(plain(f"{ready}: {clear} of {len(st)} sections are clear.", classes="subtitle"))
        for section, s in st.items():
            if not s.issues:
                continue
            text = Text(INFO[section].title + "\n", style="bold")
            for i in s.issues:
                mark, style = ISSUE_MARK[i.level]
                text.append(f"  {mark} ", style=style).append(i.message + "\n", style="not bold")
            out.append(plain(text))
        return out

    def _intent(self) -> list:
        i = self.project.intent
        out: list = [plain("Intent", classes="title"), plain(INFO["intent"].question, classes="lead")]
        rows = [
            ("Objective", i.objective, "What exactly must be achieved?"),
            ("Impact", i.impact, "Why does it matter, and to whom?"),
            ("Success looks like", i.success_looks_like, "What is a genuinely good outcome, beyond the numbers?"),
            ("Stakeholders", "\n".join(i.stakeholders), "Who cares about the result?"),
            ("Anti-goals", "\n".join(i.anti_goals), "How could the numbers be hit while the spirit is missed?"),
        ]
        for label, value, hint in rows:
            out.append(plain(Text.assemble((label, "bold"), "\n", (value, "") if value else (hint, "dim italic")), classes="fact"))
        out.append(Horizontal(Button("Edit (e)", id="edit", variant="primary"), classes="buttons"))
        out += self._framework_buttons("intent")
        if i.history:
            out.append(Label("How it evolved", classes="subtitle"))
            for h in reversed(i.history):
                out.append(plain(Text.assemble((f"{h.timestamp[:10]}  {h.part} ({h.source})", "dim"), "\n", h.statement), classes="fact"))
        return out

    def _execution(self) -> list:
        e = self.project.execution
        text = Text()
        for f in form_fields(ExecutionSettings):
            v = getattr(e, f.name)
            text.append(f"{f.label:<22}", style="bold").append(f"{v if v is not None else '-'}\n")
        return [
            plain("Execution", classes="title"),
            plain(INFO["execution"].question, classes="lead"),
            plain(text),
            Horizontal(Button("Edit (e)", id="edit", variant="primary"), classes="buttons"),
            *self._issues("execution"),
            *self._framework_buttons("execution"),
        ]

    def _section(self, section: str) -> list:
        info, items = INFO[section], self.project.items(section)
        out: list = [plain(info.title, classes="title"), plain(info.question, classes="lead")]
        if items:
            table = DataTable(cursor_type="row", zebra_stripes=True)
            table.add_columns("Name", "Details", "Measured by", "Description")
            for i in items:
                cells = [i.name, details(section, i), i.measured_by or "", i.description or ""]
                table.add_row(*(Text(c) for c in cells), key=i.name)
            out.append(table)
        else:
            out.append(plain(f"Nothing here yet, {info.example}", classes="empty"))
        out.append(
            Horizontal(
                Button(f"Add {info.singular} (a)", id="add", variant="primary"),
                Button("Edit (e)", id="edit", disabled=not items),
                Button("Delete (d)", id="delete", disabled=not items),
                classes="buttons",
            )
        )
        return out + self._issues(section) + self._framework_buttons(section)

    def _refine(self) -> list:
        p = self.project
        out: list = [
            plain("Refine", classes="title"),
            plain("Guided questions that sharpen the definition. Answers are stored with the project.", classes="lead"),
            OptionList(*self._framework_options(FRAMEWORKS), classes="frameworks"),
        ]
        if p.notes:
            out.append(Label("Notes", classes="subtitle"))
            out.append(plain("\n".join(f"• {n}" for n in p.notes)))
        if p.refinements:
            out.append(Label("Past sessions", classes="subtitle"))
        for rec in reversed(p.refinements):
            text = Text.assemble((f"{rec.timestamp[:10]}  {rec.framework}", "bold"), "\n")
            for qa in rec.qa:
                text.append(f"{qa.question}\n", style="dim").append(f"  {qa.answer}\n")
            for a in rec.actions:
                text.append(f"• {a}\n", style="green")
            out.append(plain(text, classes="fact"))
        return out

    def _export(self) -> list:
        p = self.project
        out: list = [plain("Export", classes="title"), plain(f"The project is saved in {self.ws.path}", classes="lead")]
        for key, label, content in (
            ("summary", "Summary", p.summary()),
            ("spec", "Optimiser spec", json.dumps(p.to_optimiser_spec(), indent=2)),
            ("json", "Project JSON", p.to_json()),
        ):
            out += [
                Horizontal(Label(label, classes="subtitle"), Button("Copy", id=f"copy-{key}", compact=True), classes="copy-row"),
                TextArea(content, read_only=True, id=f"text-{key}", classes="export"),
            ]
        return out

    # ---- keeping in step with the file ------------------------------------ #
    async def _pick_up_changes(self) -> None:
        if self.ws is None or len(self.screen_stack) > 1:
            return
        try:
            if self.ws.sync():
                await self.redraw()
                self.notify("Reloaded: the file was changed elsewhere.")
        except ProjectFileError as exc:
            self.notify(str(exc), severity="error", markup=False)

    async def _change(self, operation, *args) -> bool:
        try:
            operation(*args)
        except (ProjectFileError, ValueError, KeyError) as exc:
            text = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
            self.notify(f"Not saved: {text}", severity="error", timeout=10, markup=False)
            await self.redraw()
            return False
        await self.redraw()
        return True

    # ---- events ------------------------------------------------------------ #
    async def show_page(self, page: str) -> None:
        self.page = page
        await self.redraw()

    @on(OptionList.OptionHighlighted, "#nav")
    async def nav_moved(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_id and event.option_id != self.page:
            await self.show_page(event.option_id)

    @on(OptionList.OptionSelected, "#nav")
    def nav_entered(self) -> None:
        for w in self.query("#page DataTable, #page OptionList, #page Button"):
            w.focus()
            break

    @on(OptionList.OptionSelected, ".frameworks")
    def framework_chosen(self, event: OptionList.OptionSelected) -> None:
        self.run_framework(event.option_id)

    @on(DataTable.RowSelected)
    def row_chosen(self) -> None:
        self.action_edit()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        name = event.button.id or ""
        if name == "go-next":
            await self.action_next()
        elif name.startswith("copy-"):
            self.copy_to_clipboard(self.query_one(f"#text-{name[5:]}", TextArea).text)
            self.notify("Copied.")
        elif name in ("add", "edit", "delete"):
            getattr(self, f"action_{name}")()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if len(self.screen_stack) > 1 and action in ("add", "edit", "delete", "refine", "next", "open", "leave_app"):
            return False
        if self.ws is None:
            return action not in ("add", "edit", "delete", "refine", "next")
        if action == "add":
            return self.page in SECTIONS
        if action == "delete":
            return self.page in SECTIONS and bool(self.project.items(self.page))
        if action == "edit":
            return self.page in ("overview", "intent", "execution") or (
                self.page in SECTIONS and bool(self.project.items(self.page))
            )
        return True

    # ---- actions ------------------------------------------------------------ #
    def action_leave_app(self) -> None:
        self.exit()

    async def action_quit(self) -> None:  # ctrl+q, also reachable inside forms and sessions
        if isinstance(self.screen, WizardScreen):
            self.screen.action_leave()
        elif isinstance(self.screen, FormScreen):
            self.screen.action_cancel()
        else:
            self.exit()

    def _selected(self) -> Optional[str]:
        names = self.project.names(self.page)
        for table in self.query("#page DataTable"):
            if 0 <= table.cursor_row < len(names):
                return names[table.cursor_row]
        return None

    async def action_next(self) -> None:
        step = next_step(self.project)
        if step:
            await self.show_page(step[0])
            self.nav_entered()
        else:
            self.notify("Nothing left to fix.")

    @work
    async def action_add(self) -> None:
        section = self.page
        form = ModelForm(
            SECTIONS[section], taken=self.project.names(section), observables=self.project.names("observables")
        )
        item = await self.push_screen_wait(FormScreen(f"New {INFO[section].singular}", form))
        if item is not None:
            await self._change(self.ws.add, section, item)

    @work
    async def action_edit(self) -> None:
        p, section = self.project, self.page
        if section == "overview":
            info = await self.push_screen_wait(InfoScreen(p.name, p.description or ""))
            if info:
                await self._change(self.ws.set_info, *info)
        elif section == "intent":
            new = await self.push_screen_wait(FormScreen("Intent", ModelForm(Intent, p.intent)))
            if new is not None:
                await self._change(self.ws.set_intent, new)
        elif section == "execution":
            new = await self.push_screen_wait(FormScreen("Execution", ModelForm(ExecutionSettings, p.execution)))
            if new is not None:
                await self._change(self.ws.set_execution, new)
        else:
            name = self._selected()
            if name is None:
                return
            item = p.get(section, name)
            taken = [n for n in p.names(section) if n != name]
            form = ModelForm(type(item), item, taken=taken, observables=p.names("observables"))
            new = await self.push_screen_wait(FormScreen(f"Edit {name}", form))
            if new is not None:
                await self._change(self.ws.replace, section, name, new)

    @work
    async def action_delete(self) -> None:
        section, name = self.page, self._selected()
        if name is None:
            return
        choice = await self.push_screen_wait(
            Choice(f"Delete '{name}'?", [("no", "Keep it", "primary"), ("yes", "Delete", "error")])
        )
        if choice == "yes":
            await self._change(self.ws.remove, section, name)

    async def action_refine(self) -> None:
        await self.show_page("refine")
        self.nav_entered()

    @work
    async def run_framework(self, key: str) -> None:
        result = await self.push_screen_wait(WizardScreen(GuidedSession(self.project, key)))
        if result is None:
            return
        other: list[Optional[Path]] = []
        if await self._change(lambda: other.append(self.ws.commit_session(result))):
            if other[0]:
                self.notify(
                    f"The project was changed elsewhere meanwhile, so this session was saved to {other[0].name}.",
                    severity="warning", timeout=15, markup=False,
                )
            else:
                self.notify("Saved to the project.")

    @work
    async def action_open(self) -> None:
        ws = await self.push_screen_wait(OpenScreen())
        if ws is not None:
            self.ws = ws
            self.page = "overview"
            await self.redraw()
            self.query_one("#nav").focus()
        elif self.ws is None:
            self.exit()


class InfoScreen(ModalScreen[Optional[tuple[str, str]]]):
    BINDINGS = [Binding("ctrl+s", "save", "Save", priority=True), ("escape", "dismiss(None)", "Cancel")]

    def __init__(self, name: str, description: str):
        super().__init__()
        self.values = name, description

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small"):
            yield Label("Project name")
            yield Input(self.values[0], id="name")
            yield Label("One-line description")
            yield Input(self.values[1], id="description")
            with Horizontal(classes="buttons"):
                yield Button("Save (ctrl+s)", variant="primary", id="save")

    @on(Input.Submitted)
    @on(Button.Pressed)
    def action_save(self) -> None:
        self.dismiss((self.query_one("#name", Input).value, self.query_one("#description", Input).value))


def run(path: str | Path | None = None) -> None:
    CoachApp(path).run()
