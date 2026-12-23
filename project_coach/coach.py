"""The interactive coach: a menu you can move around in any order.

Use the whole menu::

    Coach(path="drone.json").run()

or call single steps from notebook cells, in any order::

    c = Coach(path="drone.json")
    c.add_item("targets")
    c.edit_item("parameters", "battery_capacity")
    c.refine("ladder")
    c.check()
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .forms import prompt_model
from .frameworks import FRAMEWORKS, Session
from .models import (
    PILLARS,
    SECTIONS,
    ExecutionSettings,
    Intent,
    IntentRevision,
    ProjectDefinition,
    Variable,
)
from .prompter import Cancelled, Prompter

_SECTION_KEYS = {str(i): s for i, s in enumerate(["intent"] + list(SECTIONS) + ["execution"], 1)}


def log_intent_edits(old: Intent, new: Intent) -> None:
    """Record a changed objective/impact in ``new.history``."""
    for part in ("objective", "impact"):
        text = getattr(new, part)
        if text and text != getattr(old, part):
            new.history.append(IntentRevision(part=part, statement=text, source="edit"))


class Coach:
    def __init__(
        self,
        project: ProjectDefinition | None = None,
        path: str | Path | None = None,
        io: Prompter | None = None,
        autosave: bool = True,
    ):
        self.path = Path(path) if path else None
        if project is None:
            project = (
                ProjectDefinition.load(self.path)
                if self.path and self.path.exists()
                else ProjectDefinition(name=self.path.stem if self.path else "untitled_project")
            )
        self.project = project
        self.io = io or Prompter()
        self.autosave = autosave
        self.dirty = False

    # ------------------------------------------------------------------ utils
    def _changed(self) -> None:
        self.project.touch()
        self.dirty = True
        if self.autosave and self.path:
            self.save()

    def save(self, path: str | Path | None = None) -> Optional[Path]:
        if path:
            self.path = Path(path)
        if not self.path:
            self.path = Path(self.io.ask("Save to file", default=f"{self.project.name}.json"))
        self.project.save(self.path)
        self.dirty = False
        return self.path

    def load(self, path: str | Path) -> ProjectDefinition:
        self.project = ProjectDefinition.load(path)
        self.path = Path(path)
        self.dirty = False
        return self.project

    # ------------------------------------------------------- item operations
    def add_item(self, section: str, preset: dict | None = None) -> Optional[Variable]:
        """Ask for a new item and add it to ``section``. Returns None if cancelled."""
        cls = SECTIONS[section]
        try:
            item = prompt_model(
                self.io, cls, preset=preset, title=f"New {cls.__name__} -> {section}", taken=self.project.names(section)
            )
            while item.name in self.project.names(section):
                self.io.say(f"'{item.name}' already exists in {section}.")
                item.name = self.io.ask("Choose another name")
        except Cancelled:
            self.io.say("(cancelled)")
            return None
        self.project.add(section, item)
        self._changed()
        self.io.say(f"Added to {section}: {item.one_line()}")
        return item

    def edit_item(self, section: str, name: str) -> Optional[Variable]:
        old = self.project.get(section, name)
        try:
            others = [n for n in self.project.names(section) if n != name]
            new = prompt_model(self.io, type(old), existing=old, title=f"Edit {section}: {name}", taken=others)
            while new.name != name and new.name in self.project.names(section):
                self.io.say(f"'{new.name}' already exists in {section}.")
                new.name = self.io.ask("Choose another name", default=name)
        except Cancelled:
            self.io.say("(cancelled, nothing changed)")
            return None
        self.project.replace(section, name, new)
        self._changed()
        return new

    def delete_item(self, section: str, name: str) -> bool:
        if self.io.confirm(f"Delete '{name}' from {section}?", default=False):
            self.project.remove(section, name)
            self._changed()
            return True
        return False

    def edit_intent(self) -> None:
        old = self.project.intent
        try:
            new = prompt_model(self.io, Intent, existing=old, title="Intent (the Why)")
        except Cancelled:
            return
        log_intent_edits(old, new)
        self.project.intent = new
        self._changed()

    def edit_execution(self) -> None:
        try:
            self.project.execution = prompt_model(
                self.io, ExecutionSettings, existing=self.project.execution, title="Execution / budget"
            )
        except Cancelled:
            return
        self._changed()

    def edit_info(self) -> None:
        p = self.project
        try:
            p.name = self.io.ask("Project name", default=p.name) or p.name
            p.description = self.io.ask("One-line description", default=p.description) or p.description
        except Cancelled:
            return
        self._changed()

    # ------------------------------------------------------------ frameworks
    def refine(self, key: str | None = None):
        """Run a question framework; its Q&A is stored in project.refinements."""
        if key is None:
            self.io.say("\nQuestion frameworks:")
            opts = [(k, f"{fw.name:<38} {fw.blurb}") for k, fw in FRAMEWORKS.items()] + [("back", "back")]
            key = self.io.choose("Framework", opts, default="back")
            if key == "back":
                return None
        fw = FRAMEWORKS[key]
        self.io.say(f"\n===== {fw.name} =====\n{fw.blurb}  (! to stop early; answers so far are kept)")
        session = Session(self, fw)
        try:
            fw.run(session)
        except Cancelled:
            session.record.summary = (session.record.summary or "") + " (stopped early)"
        rec = session.record
        if rec.qa or rec.actions:
            self.project.refinements.append(rec)
            self._changed()
            self.io.say(f"\nSaved {len(rec.qa)} answers and {len(rec.actions)} changes from '{fw.name}'.")
        return rec

    # ----------------------------------------------------------------- views
    def check(self):
        report = self.project.check()
        self.io.say(str(report))
        return report

    def show(self) -> None:
        self.io.say(self.project.summary())

    # ------------------------------------------------------------ main menu
    def _menu_text(self) -> str:
        p = self.project
        where = f"  -> {self.path}" if self.path else "  (not saved yet)"
        lines = [f"\n========== {p.name}{where}{' *' if self.dirty else ''} =========="]
        rev = {v: k for k, v in _SECTION_KEYS.items()}
        for pillar, sections in PILLARS:
            cells = []
            for s in sections:
                if s == "intent":
                    have = [k for k in ("objective", "impact") if getattr(p.intent, k)]
                    state = " + ".join(have) if have else "EMPTY: start here"
                elif s == "execution":
                    state = f"budget {p.execution.evaluation_budget}"
                else:
                    state = str(len(p.items(s)))
                cells.append(f"{rev[s]}) {s} [{state}]")
            lines.append(f"  {pillar:<23} " + "   ".join(cells))
        lines.append("  r) refine with a question framework   c) check readiness")
        lines.append("  v) view summary   j) show JSON   i) project name/description")
        lines.append("  s) save   l) load   q) quit")
        return "\n".join(lines)

    def run(self) -> ProjectDefinition:
        """Main loop. Returns the project when you quit."""
        self.io.say("Project definition coach. At any prompt: Enter keeps [value], ? help, ! cancel.")
        try:
            while True:
                self.io.say(self._menu_text())
                cmd = self.io.ask("Choose").strip().lower()
                try:
                    if cmd in _SECTION_KEYS:
                        target = _SECTION_KEYS[cmd]
                        if target == "intent":
                            self._intent_menu()
                        elif target == "execution":
                            self.edit_execution()
                        else:
                            self._section_menu(target)
                    elif cmd == "r":
                        self.refine()
                    elif cmd == "c":
                        self.check()
                    elif cmd == "v":
                        self.show()
                    elif cmd == "j":
                        self.io.say(self.project.to_json())
                    elif cmd == "i":
                        self.edit_info()
                    elif cmd == "s":
                        self.io.say(f"Saved to {self.save()}")
                    elif cmd == "l":
                        self.load(self.io.ask("Load file", default=str(self.path) if self.path else None))
                    elif cmd == "q":
                        if self.dirty and self.io.confirm("Save changes before quitting?", default=True):
                            self.save()
                        break
                    elif cmd:
                        self.io.say("Unknown choice.")
                except Cancelled:
                    self.io.say("(cancelled)")
                except (ValueError, KeyError, OSError) as exc:
                    self.io.say(f"Error: {exc}")
        except (EOFError, KeyboardInterrupt):
            self.io.say("\nLeaving coach." + (" Unsaved changes remain in coach.project." if self.dirty else ""))
        return self.project

    def _pick(self, section: str, arg: str) -> Optional[str]:
        names = self.project.names(section)
        if not names:
            self.io.say("Nothing here yet.")
            return None
        if arg.isdigit() and 1 <= int(arg) <= len(names):
            return names[int(arg) - 1]
        if arg in names:
            return arg
        if len(names) == 1:
            return names[0]
        return self.io.choose("Which one", names)

    def _section_menu(self, section: str) -> None:
        while True:
            items = self.project.items(section)
            self.io.say(f"\n--- {section} ({len(items)}) ---")
            for i, item in enumerate(items, 1):
                self.io.say(f"  {i}) {item.one_line()}")
            relevant = [k for k, fw in FRAMEWORKS.items() if section in fw.helps_with]
            self.io.say(f"  a) add   e N) edit   d N) delete   r) refine ({', '.join(relevant) or 'any'})   b) back")
            raw = self.io.ask("Choose", default="b").strip()
            cmd, _, arg = raw.partition(" ")
            cmd = cmd.lower()
            if cmd == "b":
                return
            if cmd == "a":
                self.add_item(section)
            elif cmd in ("e", "d"):
                name = self._pick(section, arg.strip())
                if name:
                    (self.edit_item if cmd == "e" else self.delete_item)(section, name)
            elif cmd == "r":
                self.refine()
            else:
                self.io.say("Unknown choice.")

    def _intent_menu(self) -> None:
        while True:
            i = self.project.intent
            self.io.say("\n--- intent (the Why) ---")
            self.io.say(f"  objective   : {i.objective or '(empty) what exactly must be achieved?'}")
            self.io.say(f"  impact      : {i.impact or '(empty) why does it matter, and to whom?'}")
            self.io.say(f"  stakeholders: {', '.join(i.stakeholders) or '-'}")
            self.io.say(f"  success     : {i.success_looks_like or '-'}")
            self.io.say(f"  anti-goals  : {'; '.join(i.anti_goals) or '-'}")
            self.io.say("  l) intent ladder (wider/narrower whys)   e) edit   g) Goodhart check   h) history   b) back")
            cmd = self.io.ask("Choose", default="b").strip().lower()
            if cmd == "b":
                return
            if cmd == "e":
                self.edit_intent()
            elif cmd == "l":
                self.refine("ladder")
            elif cmd == "g":
                self.refine("goodhart")
            elif cmd == "h":
                for rev in i.history:
                    self.io.say(f"  {rev.timestamp} {rev.part:<9} [{rev.source}] {rev.statement}")
                if not i.history:
                    self.io.say("  (no revisions yet)")
