"""Run a question framework one question at a time, for graphical front ends.

Frameworks are plain functions that call ``ask`` / ``choose`` / ... and wait for
the answer. A GUI can't wait, so :class:`GuidedSession` keeps the list of answers
and re-runs the framework on a fresh copy of the project after each one, stopping
at the first question that has no answer yet. That needs no threads, works for
any registered framework, makes "back" trivial, and leaves the real project
untouched until the session is finished.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from .coach import Coach
from .frameworks import FRAMEWORKS
from .models import ProjectDefinition, RefinementRecord
from .prompter import CLEAR, Cancelled, Prompter

SKIP_FORM = object()  # answer to a "form" question: don't add/change this item


@dataclass
class Question:
    kind: Literal["text", "choice", "confirm", "list", "form"]
    prompt: str
    default: Any = None
    help: Optional[str] = None
    options: list[tuple[str, str]] = field(default_factory=list)  # choice: (key, label)
    messages: list[str] = field(default_factory=list)  # said since the previous question
    # form questions
    cls: Optional[type] = None
    existing: Any = None
    preset: Optional[dict] = None
    taken: list[str] = field(default_factory=list)


class _NeedAnswer(BaseException):
    """Unwinds the framework. A BaseException so frameworks can't swallow it."""


class _ReplayPrompter(Prompter):
    def __init__(self, answers: list[Any], stop: bool):
        self.answers, self.stop = answers, stop
        self.pos = 0
        self.messages: list[str] = []
        self.log: list[tuple[Question, Any]] = []
        self.pending: Optional[Question] = None

    def say(self, text: str = "") -> None:
        if text.strip():
            self.messages.append(text.strip("\n"))

    def _next(self, q: Question) -> Any:
        q.prompt = q.prompt.strip()
        q.messages, self.messages = self.messages, []
        if self.pos < len(self.answers):
            answer = deepcopy(self.answers[self.pos]) if self.answers[self.pos] is not SKIP_FORM else SKIP_FORM
            self.pos += 1
            self.log.append((q, answer))
            return answer
        if self.stop:
            raise Cancelled()
        self.pending = q
        raise _NeedAnswer()

    def ask(self, prompt, default=None, help=None):
        answer = self._next(Question("text", prompt, default=default, help=help)).strip()
        return answer or (CLEAR if default else "")

    def choose(self, prompt, options, default=None, help=None):
        opts = [o if isinstance(o, tuple) else (o, o) for o in options]
        if len(opts) == 1:
            return opts[0][0]
        if default == "skip":  # a stray Enter shouldn't throw an idea away: make skipping deliberate
            default = None
        return self._next(Question("choice", prompt, default=default, help=help, options=opts))

    def confirm(self, prompt, default=False, help=None):
        return self._next(Question("confirm", prompt, default=default, help=help))

    def ask_list(self, prompt, help=None):
        return [a.strip() for a in self._next(Question("list", prompt, help=help)) if a.strip()]

    def ask_model(self, cls, existing=None, preset=None, title=None, taken=None):
        q = Question("form", title or cls.__name__, cls=cls, existing=existing, preset=preset, taken=taken or [])
        answer = self._next(q)
        if answer is SKIP_FORM:
            raise Cancelled()
        return answer


class GuidedSession:
    """One run of a framework.

    While ``question`` is set, show it and call :meth:`answer`, :meth:`back` or
    :meth:`stop`. When ``done``, commit ``result`` if :attr:`has_changes`.
    """

    def __init__(self, project: ProjectDefinition, key: str):
        self.framework = FRAMEWORKS[key]
        self.key = key
        self._original = project.model_copy(deep=True)
        self._answers: list[Any] = []
        self._stop = False
        self.draft: Any = None  # the answer just undone by back(), to pre-fill the question
        self.revision = 0  # changes on every step; handy for widget keys
        self._replay()

    def _replay(self) -> None:
        self.revision += 1
        self.error: Optional[str] = None
        self.record: Optional[RefinementRecord] = None
        io = _ReplayPrompter(self._answers, self._stop)
        coach = Coach(project=self._original.model_copy(deep=True), io=io, autosave=False)
        try:
            self.record = coach.refine(self.key)
        except _NeedAnswer:
            pass
        except Exception as exc:  # a bug in a (custom) framework must not take the app down
            self.error = f"{type(exc).__name__}: {exc}"
        self.result = coach.project
        self.question = io.pending
        self.log = io.log
        # the first message is the coach's banner; front ends show their own title
        first = self.log[0][0].messages if self.log else self.question.messages if self.question else io.messages
        if first and first[0].startswith("====="):
            del first[0]
        self.closing_messages = io.messages if self.done else []

    @property
    def done(self) -> bool:
        return self.question is None and self.error is None

    @property
    def has_changes(self) -> bool:
        return self.record is not None and bool(self.record.qa or self.record.actions)

    @property
    def can_go_back(self) -> bool:
        return bool(self._answers)

    def answer(self, value: Any) -> None:
        self._answers.append(value)
        self.draft = None
        self._replay()

    def back(self) -> None:
        if self._answers:
            self.draft = self._answers.pop()
            self._stop = False
            self._replay()

    def stop(self) -> None:
        """Finish now, keeping the answers given so far."""
        self._stop = True
        self._replay()


def describe_answer(q: Question, answer: Any) -> str:
    """A past answer in words, for the transcript."""
    if q.kind == "form":
        return "(skipped)" if answer is SKIP_FORM else answer.one_line()
    if q.kind == "confirm":
        return "yes" if answer else "no"
    if q.kind == "choice":
        return dict(q.options).get(answer, str(answer))
    if q.kind == "list":
        return "; ".join(a for a in answer if a.strip()) or "(none)"
    return answer.strip() or "(blank)"
