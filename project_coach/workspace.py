"""What the TUI and the Streamlit app share besides forms and guided sessions.

:class:`Workspace` is a project bound to its file. Every change is written at
once, and changes made elsewhere (the other interface, a notebook, an editor)
are picked up by :meth:`Workspace.sync` rather than overwritten.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from .coach import log_intent_edits
from .forms import _fmt
from .models import SECTIONS, ExecutionSettings, Intent, ProjectDefinition, Variable
from .validation import Issue


class ProjectFileError(Exception):
    """The file can't be read as a project, or can't be written. The message is for the user."""


# --------------------------------------------------------------------------- #
# Wording: one place, so both interfaces explain things the same way
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SectionInfo:
    title: str
    pillar: str
    question: str
    example: str
    singular: str = ""


INFO: dict[str, SectionInfo] = {
    "intent": SectionInfo("Intent", "Why", "What must be achieved, and why does it matter?", ""),
    "targets": SectionInfo(
        "Targets", "What", "Which numbers tell you the goal is met?",
        "e.g. maximise flight time (min), worst acceptable 4", "target",
    ),
    "constraints": SectionInfo(
        "Constraints", "What", "What must never be violated?",
        "e.g. motor temperature stays at or below 80 degC", "constraint",
    ),
    "parameters": SectionInfo(
        "Parameters", "How", "What can you change, and within what range?",
        "e.g. battery capacity, 2000 to 5000 mAh", "parameter",
    ),
    "observables": SectionInfo(
        "Observables", "How", "What will you measure to know you are winning?",
        "e.g. a radar gun reading speed, noise about 0.5 m/s", "observable",
    ),
    "environment": SectionInfo(
        "Assumptions", "Where", "What are you taking for granted about the world?",
        "e.g. races are flown near sea level", "assumption",
    ),
    "uncertainties": SectionInfo(
        "Risks", "What if", "What could move the outcome that you don't control?",
        "e.g. ambient temperature, -5 to 30 degC", "risk",
    ),
    "execution": SectionInfo("Execution", "Budget", "How many experiments can you afford, and how good are they?", ""),
}


@dataclass
class SectionStatus:
    level: str  # "error", "warning", "empty" or "ok"
    count: Optional[int]  # number of items; None for intent and execution
    issues: list[Issue]


def statuses(p: ProjectDefinition) -> dict[str, SectionStatus]:
    report = p.check()
    out = {}
    for section in INFO:
        issues = [i for i in report if i.section == section]
        levels = {i.level for i in issues}
        count = len(p.items(section)) if section in SECTIONS else None
        level = next((lv for lv in ("error", "warning") if lv in levels), "empty" if count == 0 else "ok")
        out[section] = SectionStatus(level, count, issues)
    return out


def next_step(p: ProjectDefinition) -> Optional[tuple[str, str]]:
    """The most useful thing to do next, as ``(section, message)``."""
    st = statuses(p)
    for level in ("error", "warning"):
        for section, s in st.items():
            for issue in s.issues:
                if issue.level == level:
                    return section, issue.message
    for section, s in st.items():
        if s.level == "empty":
            return section, INFO[section].question
    return None


def _num(v: float | None) -> str:
    return _fmt(v) or ""


def details(section: str, item: Variable) -> str:
    """The defining facts of an item (without its name), on one line."""
    unit = f" {item.unit}" if item.unit else ""
    if section == "targets":
        goal = f"hit {_num(item.target_value)}{unit}" if item.direction == "target" else item.direction
        parts = [goal]
        if item.threshold is not None:
            parts.append(f"worst acceptable {_num(item.threshold)}{unit}")
        if item.value is not None:
            parts.append(f"now {_num(item.value)}{unit}")
        return ", ".join(parts)
    if section == "constraints":
        limits = " and ".join(item.as_inequalities())
        return f"{limits}{unit}" + ("" if item.hard else " (soft)")
    if section == "parameters":
        if item.kind in ("continuous", "integer"):
            lo, hi = item.bounds
            return f"{_num(lo)} to {_num(hi)}{unit}, {item.kind}" + (", log scale" if item.log_scale else "")
        return f"{' | '.join(item.choices)} ({item.kind})"
    if section == "observables":
        return f"noise {_num(item.noise_std)}{unit}" if item.noise_std is not None else (item.unit or "")
    if section == "environment":
        return item.statement
    if section == "uncertainties":
        lo_hi = item.expected_range
        parts = [f"{_num(lo_hi[0])} to {_num(lo_hi[1])}{unit}"] if lo_hi else []
        if item.impact:
            parts.append(item.impact)
        return ", ".join(parts)
    return ""


# --------------------------------------------------------------------------- #
# The project and its file
# --------------------------------------------------------------------------- #
def read_project(path: Path) -> ProjectDefinition:
    try:
        return ProjectDefinition.load(path)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(x) for x in first["loc"]) or "file"
        raise ProjectFileError(
            f"{path.name} is not a project definition file ({where}: {first['msg'].removeprefix('Value error, ')})."
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProjectFileError(f"{path.name} is not valid JSON ({exc}).") from exc
    except OSError as exc:
        raise ProjectFileError(f"Can't read {path}: {exc.strerror or exc}.") from exc


def find_projects(folder: str | Path = ".") -> list[Path]:
    """Files in ``folder`` that open as projects, most recently changed first."""
    out = []
    for path in Path(folder).glob("*.json"):
        try:
            read_project(path)
            out.append((path.stat().st_mtime, path))
        except (ProjectFileError, OSError):
            continue
    return [p for _, p in sorted(out, reverse=True)]


class Workspace:
    def __init__(self, path: str | Path):
        path = Path(path).expanduser()
        if not path.suffix:
            path = path.with_suffix(".json")
        self.path = path.resolve()
        if self.path.is_dir():
            raise ProjectFileError(f"{self.path} is a folder.")
        self._stamp = self._read_stamp()
        self.project = read_project(self.path) if self._stamp else ProjectDefinition(name=self.path.stem)

    # ---- file ------------------------------------------------------------- #
    def _read_stamp(self) -> Optional[tuple[int, int]]:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ProjectFileError(f"Can't read {self.path}: {exc.strerror or exc}.") from exc
        return st.st_mtime_ns, st.st_size

    def sync(self) -> bool:
        """Reload if the file was changed elsewhere. True if it was."""
        stamp = self._read_stamp()
        if stamp is None or stamp == self._stamp:
            return False
        self.project = read_project(self.path)
        self._stamp = stamp
        return True

    def _write(self, project: ProjectDefinition, path: Path) -> None:
        # write next to the file, then swap: a reader never sees half a file
        tmp = path.with_name(f".{path.name}.tmp")
        try:
            tmp.write_text(project.to_json(), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            raise ProjectFileError(f"Can't write {path}: {exc.strerror or exc}.") from exc

    def _apply(self, change) -> None:
        """Apply ``change(project)`` to the latest version and save; all or nothing."""
        self.sync()
        draft = self.project.model_copy(deep=True)
        change(draft)
        draft.touch()
        self._write(draft, self.path)
        self.project = draft
        self._stamp = self._read_stamp()

    # ---- changes ---------------------------------------------------------- #
    def add(self, section: str, item: Variable) -> None:
        self._apply(lambda p: p.add(section, item))

    def replace(self, section: str, name: str, item: Variable) -> None:
        self._apply(lambda p: p.replace(section, name, item))

    def remove(self, section: str, name: str) -> None:
        self._apply(lambda p: p.remove(section, name))

    def set_intent(self, intent: Intent) -> None:
        def change(p: ProjectDefinition) -> None:
            new = intent.model_copy(deep=True)
            new.history = list(p.intent.history)
            log_intent_edits(p.intent, new)
            p.intent = new

        self._apply(change)

    def set_execution(self, execution: ExecutionSettings) -> None:
        self._apply(lambda p: setattr(p, "execution", execution))

    def set_info(self, name: str, description: str) -> None:
        def change(p: ProjectDefinition) -> None:
            p.name = name.strip() or p.name
            p.description = description.strip() or None

        self._apply(change)

    def commit_session(self, result: ProjectDefinition) -> Optional[Path]:
        """Save the outcome of a guided session.

        If the file changed meanwhile, both versions are kept: the session goes
        to a new file next to it, whose path is returned.
        """
        stamp = self._read_stamp()
        if stamp is not None and stamp != self._stamp:
            n = 1
            while (other := self.path.with_name(f"{self.path.stem}_session{n}.json")).exists():
                n += 1
            self._write(result, other)
            self.sync()
            return other
        self._write(result, self.path)
        self.project = result
        self._stamp = self._read_stamp()
        return None
