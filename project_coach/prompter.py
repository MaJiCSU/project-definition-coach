"""Input/output layer.

Everything the coach says or asks goes through a ``Prompter``. The default one
uses ``print``/``input``, which work both in a terminal and in a Jupyter
notebook. Swap it for :class:`ScriptedPrompter` to drive the coach from a list
of answers (tests, demos), or subclass it for a GUI or a chat front end.

Conventions while answering:
    <Enter>  keep the value shown in [brackets]
    ~        clear the value (set it to empty / None)
    ?        show help for this question
    !        cancel the current form
"""

from __future__ import annotations

from collections import deque
from typing import Iterable, Optional, Sequence

CLEAR = "~"
HELP = "?"
CANCEL = "!"


class Cancelled(Exception):
    """Raised when the user types '!' to abandon the current form."""


class Prompter:
    def say(self, text: str = "") -> None:
        print(text)

    def _input(self, prompt: str) -> str:
        return input(prompt)

    # ---- primitives -------------------------------------------------------- #
    def ask(self, prompt: str, default: Optional[str] = None, help: Optional[str] = None) -> str:
        """Ask for free text. Returns ``default`` on <Enter>, ``CLEAR`` if the user typed '~'."""
        shown = f" [{default}]" if default not in (None, "") else ""
        while True:
            raw = self._input(f"{prompt}{shown}: ").strip()
            if raw == CANCEL:
                raise Cancelled()
            if raw == HELP:
                self.say(help or "(no help for this question)")
                continue
            if raw == "" and default is not None:
                return str(default)
            return raw

    def choose(
        self,
        prompt: str,
        options: Sequence[str] | Sequence[tuple[str, str]],
        default: Optional[str] = None,
        help: Optional[str] = None,
    ) -> str:
        """Pick one option by number or key. Options may be ``"key"`` or ``("key", "label")``."""
        opts = [o if isinstance(o, tuple) else (o, o) for o in options]
        keys = [k for k, _ in opts]
        if len(opts) == 1:  # nothing to choose
            return keys[0]
        for i, (k, label) in enumerate(opts, 1):
            mark = " *" if k == default else ""
            self.say(f"  {i}) {label}{mark}")
        while True:
            raw = self.ask(prompt, default=default, help=help)
            if raw.isdigit() and 1 <= int(raw) <= len(opts):
                return keys[int(raw) - 1]
            if raw in keys:
                return raw
            matches = [k for k in keys if k.lower().startswith(raw.lower())] if raw else []
            if len(matches) == 1:
                return matches[0]
            self.say(f"  Please type a number from 1 to {len(opts)} (or Enter for the one marked *).")

    def confirm(self, prompt: str, default: bool = False, help: Optional[str] = None) -> bool:
        d = "y" if default else "n"
        while True:
            raw = self.ask(f"{prompt} (y/n)", default=d, help=help).lower()
            if raw in ("y", "yes", "true", "1"):
                return True
            if raw in ("n", "no", "false", "0"):
                return False
            self.say("  Please answer y or n.")

    def ask_list(self, prompt: str, help: Optional[str] = None) -> list[str]:
        """Collect several answers, one per line, until a blank line."""
        self.say(f"{prompt} (one per line, blank line to finish)")
        out = []
        while True:
            raw = self.ask("  -", help=help)
            if not raw or raw == CLEAR:
                return out
            out.append(raw)


class ScriptedPrompter(Prompter):
    """Answers questions from a list. Handy for tests and notebook demos.

    Each answer is consumed by one ``input`` call. If the script runs out an
    ``EOFError`` is raised (the coach treats that like quitting).
    """

    def __init__(self, answers: Iterable[str], echo: bool = True):
        self.answers = deque(answers)
        self.echo = echo
        self.transcript: list[tuple[str, str]] = []

    def say(self, text: str = "") -> None:
        if self.echo:
            print(text)

    def _input(self, prompt: str) -> str:
        if not self.answers:
            raise EOFError(f"script exhausted at prompt: {prompt!r}")
        answer = self.answers.popleft()
        self.transcript.append((prompt, answer))
        if self.echo:
            print(f"{prompt}{answer}")
        return answer

    def feed(self, *answers: str) -> "ScriptedPrompter":
        self.answers.extend(answers)
        return self
