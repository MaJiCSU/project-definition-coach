"""Question frameworks that help refine a project definition.

Each framework asks a series of questions, may change the project (revise the
intent, add a constraint...), and returns a :class:`RefinementRecord` with
every question/answer and every change. The record is stored in
``project.refinements``, so the reasoning travels with the JSON.

Add your own by subclassing :class:`Framework` (full control) or by creating a
:class:`QuestionSet` (just a list of questions), then ``register(...)`` it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Optional, Sequence

from .models import QA, RefinementRecord, Variable
from .prompter import CLEAR

if TYPE_CHECKING:
    from .coach import Coach


def slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", text.strip()).strip("_").lower()
    return s if s and not s[0].isdigit() else f"x_{s}"


# --------------------------------------------------------------------------- #
# Session helper: asks questions and records them
# --------------------------------------------------------------------------- #
class Session:
    def __init__(self, coach: "Coach", framework: "Framework"):
        self.coach = coach
        self.io = coach.io
        self.project = coach.project
        self.record = RefinementRecord(framework=framework.name)

    def _log(self, q: str, a: str) -> None:
        self.record.qa.append(QA(question=q, answer=a))

    def ask(self, q: str, default: Optional[str] = None, help: Optional[str] = None) -> str:
        a = self.io.ask(q, default=default, help=help)
        a = "" if a == CLEAR else a
        if a:
            self._log(q, a)
        return a

    def choose(self, q: str, options, default: Optional[str] = None) -> str:
        k = self.io.choose(q, options, default=default)
        self._log(q, k)
        return k

    def confirm(self, q: str, default: bool = False) -> bool:
        b = self.io.confirm(q, default=default)
        self._log(q, "yes" if b else "no")
        return b

    def ask_list(self, q: str) -> list[str]:
        items = self.io.ask_list(q)
        if items:
            self._log(q, "; ".join(items))
        return items

    def action(self, text: str) -> None:
        self.record.actions.append(text)

    def add(self, section: str, preset: dict | None = None) -> Optional[Variable]:
        item = self.coach.add_item(section, preset=preset)
        if item is not None:
            self.action(f"added {section}: {item.name}")
        return item

    def classify(self, text: str, options: Sequence[tuple[str, str]]) -> Optional[str]:
        """Ask where an idea belongs and add it there. Returns the chosen key."""
        self.io.say(f"\n'{text}'")
        key = self.io.choose("  best captured as", list(options) + [("skip", "skip / not relevant")], default="skip")
        self._log(f"Where does '{text}' belong?", key)
        if key == "skip":
            return None
        if key == "anti_goal":
            self.project.intent.anti_goals.append(text)
            self.action(f"added anti-goal: {text}")
            return key
        preset = {"name": slug(text), "description": text}
        if key == "environment":
            preset["statement"] = text
        self.add(key, preset=preset)
        return key


WHERE_OPTIONS = {
    "parameters": "a parameter (we control it)",
    "uncertainties": "an uncertainty (we don't control it)",
    "environment": "an assumption (we hold it fixed)",
    "targets": "a target (something to optimise)",
    "constraints": "a constraint (a hard limit)",
    "observables": "an observable (something to measure)",
    "anti_goal": "an anti-goal (a way to 'win' wrongly)",
}


def _opts(*keys: str) -> list[tuple[str, str]]:
    return [(k, WHERE_OPTIONS[k]) for k in keys]


# --------------------------------------------------------------------------- #
# Base classes
# --------------------------------------------------------------------------- #
class Framework:
    key: str = ""
    name: str = ""
    blurb: str = ""
    helps_with: tuple[str, ...] = ()

    def run(self, s: Session) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


class QuestionSet(Framework):
    """A framework defined only by questions.

    If ``section`` is given, the questions are asked for each item of that
    section, and ``{name}``, ``{unit}``, ``{direction}``... are filled from it.
    """

    def __init__(self, key: str, name: str, blurb: str, questions: list[str], section: str | None = None):
        self.key, self.name, self.blurb, self.questions, self.section = key, name, blurb, questions, section
        self.helps_with = (section,) if section else ()

    def run(self, s: Session) -> None:
        items: list = [None]
        if self.section:
            items = s.project.items(self.section)
            if not items:
                s.io.say(f"No {self.section} yet: add some first.")
                return
            if len(items) > 1:
                pick = s.choose("Which item?", [("all", "all of them")] + [(i.name, i.name) for i in items], default="all")
                items = items if pick == "all" else [s.project.get(self.section, pick)]
        for item in items:
            ctx = item.model_dump() if item is not None else {}
            ctx = {k: ("" if v is None else v) for k, v in ctx.items()}
            if item is not None:
                s.io.say(f"\n-- {item.name} --")
                s.record.focus = item.name if len(items) == 1 else self.section
            for q in self.questions:
                s.ask(q.format(**ctx) if ctx else q)


# --------------------------------------------------------------------------- #
# Built-in frameworks
# --------------------------------------------------------------------------- #
def _short(text: str, n: int = 70) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 3].rstrip() + "..."


class IntentLadder(Framework):
    """Ask 'why' in two directions.

    Wider ('why does it matter?') climbs towards the IMPACT.
    Narrower ('why this, specifically?') climbs down towards the OBJECTIVE,
    and turns up the quantities to measure, limit and adjust.
    """

    key = "ladder"
    name = "Intent ladder (wider / narrower)"
    blurb = "Ask 'why does it matter?' to find the impact, and 'why this?' to sharpen the objective."
    helps_with = ("intent", "targets", "constraints", "parameters")

    # Each question can quote the previous answer as {prev}. The last one repeats.
    WIDER = [
        'Why does "{prev}" matter?',
        "What would that make possible?",
        "Who benefits from that, and how?",
        "And why does that matter?",
    ]
    NARROWER = [
        'Why is "{prev}" the thing to aim at, rather than something else?',
        "What is actually stopping it today?",
        "What would have to change to remove that obstacle?",
        "How would you know it had been achieved? What would you measure?",
    ]

    def run(self, s: Session) -> None:
        intent = s.project.intent
        s.io.say(
            "Start from the goal as you would describe it today. Then look WIDER (why it matters: the impact)\n"
            "and NARROWER (why this, specifically: the objective). Leave an answer blank to move on."
        )
        start = s.ask("The goal as you'd describe it today", default=intent.objective or None)
        if not start:
            s.io.say("Nothing to work from.")
            return
        direction = s.choose(
            "Which way?",
            [("both", "both: wider, then narrower"), ("wider", "wider only (impact)"), ("narrower", "narrower only (objective)")],
            default="both",
        )
        s.record.focus = direction

        if direction in ("both", "wider"):
            s.io.say("\n== Looking WIDER: why does it matter? ==")
            chain = self._climb(s, start, self.WIDER, limit=5, stop_on_blank=True)
            self._show(s, chain)
            proposal = intent.impact or (chain[-1] if len(chain) > 1 else None)
            text = s.ask("Write the IMPACT in one sentence: the difference this makes, and for whom", default=proposal)
            if intent.revise("impact", text, source="ladder"):
                s.action("set intent.impact")

        if direction in ("both", "narrower"):
            s.io.say("\n== Looking NARROWER: why this, specifically? ==")
            chain = self._climb(s, start, self.NARROWER, limit=len(self.NARROWER), stop_on_blank=False)
            self._show(s, chain)
            text = s.ask(
                "Write the OBJECTIVE in one sentence: what exactly must be achieved",
                default=intent.objective or start,
            )
            if intent.revise("objective", text, source="ladder"):
                s.action("set intent.objective")
            if len(chain) > 1:
                s.io.say(
                    "\nThe narrower answers usually name the quantities to optimise: things to measure (targets),\n"
                    "limits (constraints) and things you can adjust (parameters)."
                )
                for q in s.ask_list("List any you can see in your answers"):
                    s.classify(q, _opts("targets", "constraints", "parameters", "uncertainties"))
        s.record.summary = f"objective: {intent.objective} | impact: {intent.impact}"

    @staticmethod
    def _climb(s: Session, start: str, questions: list[str], limit: int, stop_on_blank: bool) -> list[str]:
        chain = [start]
        for i in range(limit):
            q = questions[min(i, len(questions) - 1)].format(prev=_short(chain[-1]))
            a = s.ask(f"{q} (blank to {'stop' if stop_on_blank else 'skip'})")
            if a:
                chain.append(a)
            elif stop_on_blank:
                break
        return chain

    @staticmethod
    def _show(s: Session, chain: list[str]) -> None:
        if len(chain) > 1:
            for depth, c in enumerate(chain):
                s.io.say(f"  {'   ' * depth}-> {c}")


class FiveW1H(Framework):
    key = "5w1h"
    name = "Who / What / Where / When / Why / How"
    blurb = "Check the problem from six angles; fills stakeholders, assumptions, measurements."
    helps_with = ("intent", "environment", "observables", "execution")

    def run(self, s: Session) -> None:
        p = s.project

        who = s.ask(
            "WHO cares about the result, runs the experiments, or is affected? (comma separated)",
            default=", ".join(p.intent.stakeholders) or None,
        )
        if who:
            new = [w.strip() for w in who.split(",") if w.strip() and w.strip() not in p.intent.stakeholders]
            if new:
                p.intent.stakeholders.extend(new)
                s.action(f"added stakeholders: {new}")

        what = s.ask("WHAT will be different, concretely, when this succeeds?", default=p.intent.success_looks_like)
        if what and what != p.intent.success_looks_like:
            p.intent.success_looks_like = what
            s.action("set success_looks_like")

        where = s.ask("WHERE will experiments run, and under what conditions? (blank to skip)")
        if where and s.confirm("Record a condition from that as an environment assumption?", default=True):
            s.add("environment", preset={"statement": where})

        when = s.ask("WHEN is the result needed?")
        if when:
            p.notes.append(f"Deadline: {when}")
            s.action("noted deadline")
        t_eval = s.ask("How long does one experiment take?", default=p.execution.time_per_evaluation)
        if t_eval and t_eval != p.execution.time_per_evaluation:
            p.execution.time_per_evaluation = t_eval
            s.action("set execution.time_per_evaluation")

        obs = set(p.names("observables"))
        for t in p.targets:
            if t.measured_by and (t.measured_by in obs or not obs):
                continue
            how = s.ask(f"HOW will '{t.name}' be measured? (sensor, procedure...)", default=t.measured_by)
            if not how:
                continue
            if how != t.measured_by:
                t.measured_by = how
                s.action(f"set {t.name}.measured_by = {how}")
            if how not in obs and s.confirm(f"Add '{how}' as an observable?", default=True):
                if s.add("observables", preset={"name": slug(how), "description": how}):
                    t.measured_by = p.observables[-1].name
                    obs.add(t.measured_by)

        why = s.ask("WHY does this matter, and to whom? (the impact, in one line)", default=p.intent.impact or None)
        if p.intent.revise("impact", why or "", source="5W1H"):
            s.action("set intent.impact")
        s.io.say("Tip: run the Intent ladder to dig further, wider and narrower.")


class MECE(Framework):
    key = "mece"
    name = "MECE review"
    blurb = "Mutually exclusive (no overlaps), collectively exhaustive (nothing missing)."
    helps_with = ("parameters", "targets", "uncertainties")

    def run(self, s: Session) -> None:
        p = s.project
        s.io.say("\n== Levers ==")
        for prm in p.parameters:
            s.io.say(f"  - {prm.one_line()}")
        if len(p.parameters) > 1:
            overlap = s.ask("Mutually exclusive? Name parameters that overlap or are tightly coupled (blank if none)")
            if overlap:
                s.io.say(
                    "Tip: re-parametrise (e.g. total + ratio instead of two coupled amounts) "
                    "or add a parameter constraint so the optimiser doesn't waste runs."
                )
                if s.confirm("Add a parameter constraint now?", default=False):
                    s.add("constraints", preset={"applies_to": "parameter"})
        for m in s.ask_list("Collectively exhaustive? What else influences the outcome that isn't listed?"):
            s.classify(m, _opts("parameters", "uncertainties", "environment"))

        s.io.say("\n== Outcomes ==")
        for t in p.targets:
            s.io.say(f"  - {t.one_line()}")
        for c in p.constraints:
            s.io.say(f"  - {c.one_line()}")
        if len(p.targets) > 1:
            overlap = s.ask("Do any targets measure the same thing? Could one become a constraint? (blank if none)")
            if overlap:
                s.io.say("Tip: highly correlated objectives add cost without information. Keep one, constrain the other.")
        for m in s.ask_list("What outcomes do stakeholders care about that aren't a target or constraint yet?"):
            s.classify(m, _opts("targets", "constraints", "observables"))


class GoodhartCheck(Framework):
    key = "goodhart"
    name = "Goodhart / gaming check"
    blurb = "For each target: how could it be 'won' while betraying the intent?"
    helps_with = ("intent", "constraints")

    def run(self, s: Session) -> None:
        p = s.project
        if not p.targets:
            s.io.say("Add some targets first.")
            return
        s.io.say(f"Objective: {p.intent.objective or '(not set)'}")
        s.io.say(f"Impact   : {p.intent.impact or '(not set)'}")
        verbs = {"maximize": "pushed up", "minimize": "pushed down", "target": "hit"}
        for t in p.targets:
            a = s.ask(f"How could '{t.name}' be {verbs[t.direction]} while the real intent is betrayed? (blank: no idea)")
            if not a:
                continue
            p.intent.anti_goals.append(a)
            s.action(f"added anti-goal: {a}")
            if s.confirm("Add a constraint (or target) that blocks this?", default=True):
                s.add(s.choose("Add a", ["constraints", "targets"], default="constraints"))


class PreMortem(Framework):
    key = "premortem"
    name = "Pre-mortem"
    blurb = "Imagine it failed despite hitting the numbers. Why?"
    helps_with = ("uncertainties", "environment", "constraints")

    def run(self, s: Session) -> None:
        reasons = s.ask_list(
            "Imagine six months on: the optimisation hit every number, yet the project is judged a failure. What went wrong?"
        )
        for r in reasons:
            s.classify(r, _opts("uncertainties", "environment", "constraints", "targets", "anti_goal"))
        s.record.summary = f"{len(reasons)} failure modes considered"


class BoundsSanity(Framework):
    key = "bounds"
    name = "Bounds & smoothness check"
    blurb = "Where do bounds come from, is the optimum inside them, is the response smooth?"
    helps_with = ("parameters",)

    def run(self, s: Session) -> None:
        p = s.project
        numeric = [x for x in p.parameters if x.kind in ("continuous", "integer")]
        if not numeric:
            s.io.say("No continuous/integer parameters to check.")
            return
        for prm in numeric:
            lo, hi = prm.bounds
            s.io.say(f"\n-- {prm.one_line()} --")
            src = s.choose(
                f"The bounds of '{prm.name}' come from",
                [("limit", "a physical or safety limit"), ("range", "the known operating range"), ("guess", "a guess")],
                default="range",
            )
            if src == "guess":
                s.ask("What quick test or source could firm these bounds up?")
            where = s.choose(
                "Where do you expect the best value?",
                [("inside", "comfortably inside"), ("edge", "near an edge"), ("unknown", "no idea")],
                default="unknown",
            )
            if where == "edge" and src != "limit":
                s.io.say("The optimiser can't find an optimum outside the bounds. Widen the bounds if it is safe.")
                if s.confirm("Edit this parameter now?", default=True):
                    if self._edit(s, prm.name):
                        prm = p.get("parameters", prm.name)
            if not prm.log_scale and prm.bounds[0] > 0 and prm.bounds[1] / prm.bounds[0] >= 100:
                if s.confirm(f"Bounds span {prm.bounds[1] / prm.bounds[0]:.0f}x. Search on a log scale?", default=True):
                    p.update("parameters", prm.name, log_scale=True)
                    s.action(f"set {prm.name}.log_scale = True")
            if not s.confirm("Do small changes in it cause small changes in the outcome (smooth)?", default=True):
                note = f"{prm.name}: response may be non-smooth; consider a transform or a less smooth (Matern 1/2) kernel."
                p.notes.append(note)
                s.action(f"noted: {note}")

    @staticmethod
    def _edit(s: Session, name: str) -> bool:
        item = s.coach.edit_item("parameters", name)
        if item is not None:
            s.action(f"edited parameters: {name}")
        return item is not None


SMART = QuestionSet(
    key="smart",
    name="SMART targets",
    blurb="Specific, Measurable, Achievable, Relevant, Time-bound, per target.",
    section="targets",
    questions=[
        "Specific: what exactly is '{name}' and under which conditions is it measured?",
        "Measurable: how is it measured (currently: '{measured_by}') and how precisely?",
        "Achievable: what would be a realistic value, compared with today ('{value}')?",
        "Relevant: how does '{name}' serve the objective and impact?",
        "Time-bound: by when, or within how many experiments, should it be reached?",
    ],
)

# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
FRAMEWORKS: dict[str, Framework] = {}


def register(fw: Framework) -> Framework:
    FRAMEWORKS[fw.key] = fw
    return fw


for _fw in (IntentLadder(), FiveW1H(), MECE(), GoodhartCheck(), PreMortem(), BoundsSanity(), SMART):
    register(_fw)
