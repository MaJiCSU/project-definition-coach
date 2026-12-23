"""Cross-field "is this ready to optimise?" checks.

Pydantic enforces that each item is well formed. These checks look at the
project as a whole and say whether an optimisation campaign could be set up from it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from .models import ProjectDefinition

Level = Literal["error", "warning", "info"]
_ICON = {"error": "[X]", "warning": "[!]", "info": "[i]"}


@dataclass
class Issue:
    level: Level
    section: str
    message: str

    def __str__(self) -> str:
        return f"{_ICON[self.level]} {self.section}: {self.message}"


class ReadinessReport(list):
    """A list of :class:`Issue` with a few conveniences."""

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self if i.level == "error"]

    @property
    def ready(self) -> bool:
        return not self.errors

    def __str__(self) -> str:
        if not self:
            return "Ready to optimise: no issues found."
        head = "Ready to optimise (with warnings)." if self.ready else "Not ready to optimise yet."
        order = {"error": 0, "warning": 1, "info": 2}
        return "\n".join([head] + [str(i) for i in sorted(self, key=lambda i: order[i.level])])

    def _repr_pretty_(self, p, cycle):  # nice display in Jupyter
        p.text(str(self))


def check_readiness(p: ProjectDefinition) -> ReadinessReport:
    r = ReadinessReport()
    add = lambda level, section, msg: r.append(Issue(level, section, msg))  # noqa: E731

    # ---- Intent -------------------------------------------------------------
    if not p.intent.objective.strip():
        add("error", "intent", "No objective: what exactly must be achieved? (try the Intent ladder)")
    if not p.intent.impact.strip():
        add("warning", "intent", "No impact: why does it matter, and to whom? (try the Intent ladder)")
    if not p.intent.anti_goals:
        add("info", "intent", "No anti-goals recorded. The Goodhart check framework can help.")

    # ---- Targets ------------------------------------------------------------
    if not p.targets:
        add("error", "targets", "At least one target (objective) is needed.")
    if len(p.targets) > 1:
        missing = [t.name for t in p.targets if t.threshold is None]
        if missing:
            add(
                "warning",
                "targets",
                f"Multi-objective problem: thresholds help set the reference point. Missing for: {missing}",
            )
    if len(p.targets) > 4:
        add("warning", "targets", "More than 4 objectives is hard to trade off. Can some become constraints?")

    obs_names = set(p.names("observables"))
    for t in p.targets:
        if not t.measured_by:
            add("warning", "targets", f"'{t.name}' has no measured_by. How will you know its value?")
        elif obs_names and t.measured_by not in obs_names:
            add("info", "targets", f"'{t.name}' is measured_by '{t.measured_by}', which is not a listed observable.")
        if not t.unit:
            add("info", "targets", f"'{t.name}' has no unit.")

    # ---- Parameters ---------------------------------------------------------
    d = len(p.parameters)
    if d == 0:
        add("error", "parameters", "No parameters. The optimiser needs at least one lever to search over.")
    elif d > 20:
        add("warning", "parameters", f"{d} parameters: standard GPs struggle above about 20 dimensions. Consider screening first.")
    for prm in p.parameters:
        if prm.kind == "categorical":
            add("info", "parameters", f"'{prm.name}' is categorical. GPs handle these less naturally (one-hot or special kernels).")
        if prm.kind in ("continuous", "integer") and prm.bounds and not prm.log_scale:
            lo, hi = prm.bounds
            if lo > 0 and hi / lo >= 100:
                add("info", "parameters", f"'{prm.name}' spans {hi / lo:.0f}x. Consider log_scale.")
        if prm.kind == "integer" and prm.bounds:
            n = int(math.floor(prm.bounds[1]) - math.ceil(prm.bounds[0]) + 1)
            if n <= 1:
                add("error", "parameters", f"'{prm.name}' has no integer values inside its bounds.")

    # ---- Constraints --------------------------------------------------------
    param_names = set(p.names("parameters"))
    outcome_names = set(p.names("targets")) | obs_names
    for c in p.constraints:
        if c.applies_to == "parameter" and c.expression:
            unknown = _identifiers(c.expression) - param_names
            if unknown:
                add("warning", "constraints", f"'{c.name}' expression uses unknown parameters: {sorted(unknown)}")
        if c.applies_to == "outcome" and outcome_names and c.name not in outcome_names and not c.measured_by:
            add("warning", "constraints", f"Outcome constraint '{c.name}' is not a target or observable and has no measured_by.")
    if not p.constraints:
        add("info", "constraints", "No constraints. Are there really no 'hard no's'?")

    # ---- Observables / context / uncertainty --------------------------------
    if not p.observables:
        add("info", "observables", "No observables listed. Which sensors or data tell you if you are winning?")
    if not p.environment:
        add("info", "environment", "No assumptions recorded. What are you taking for granted?")
    if not p.uncertainties:
        add("info", "uncertainties", "No risk factors. What could change that you don't control?")
    for u in p.uncertainties:
        if u.observable_at_evaluation:
            add("info", "uncertainties", f"'{u.name}' is measurable at evaluation: the optimiser can take it into account.")

    # ---- Execution ----------------------------------------------------------
    e = p.execution
    if e.evaluation_budget is None:
        add("warning", "execution", "No evaluation budget. How many experiments can you afford?")
    elif d:
        init = e.initial_design_size if e.initial_design_size is not None else 2 * (d + 1)
        if e.evaluation_budget <= init:
            add("error", "execution", f"Budget ({e.evaluation_budget}) leaves nothing after the initial design ({init}).")
        elif e.evaluation_budget < init + 5 * d:
            add("warning", "execution", f"Budget ({e.evaluation_budget}) is tight for {d} parameters. The optimiser may not converge.")
    if e.noise_level == "unknown":
        add("info", "execution", "Noise level unknown. Repeat a baseline experiment a few times to estimate it.")

    return r


def _identifiers(expr: str) -> set[str]:
    import re

    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expr))
