"""Pydantic data model for a optimisation project definition.

The model follows five pillars (plus an execution block describing the experiment budget):

1. Intent (Why)          -> intent: objective (narrower) + impact (wider), Goodhart guard
2. Targets (What)        -> targets, constraints
3. Levers (How)          -> parameters, observables
4. Context (Where)       -> environment (assumptions)
5. Uncertainty (What if) -> uncertainties (risk factors)
+  Execution             -> evaluation budget, batch size, noise...

Every list item inherits from :class:`Variable`, which carries the common
fields (name, unit, description, measured_by).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar, Literal, Optional

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

SCHEMA_VERSION = "0.1.0"

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Fields tagged with this extra are not asked for by the interactive forms.
NO_PROMPT = {"prompt": False}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# Common base
# --------------------------------------------------------------------------- #
class Variable(BaseModel):
    """Fields shared by targets, constraints, parameters, observables, etc."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True, populate_by_name=True)

    section: ClassVar[str] = ""

    name: str = Field(
        ...,
        description="Short identifier. Spaces/hyphens become underscores, e.g. 'battery_capacity'.",
    )
    unit: Optional[str] = Field(
        None, description="Unit of measure, e.g. m/s, USD, mAh. Use 'dimensionless' if none."
    )
    description: Optional[str] = Field(None, description="What this is, in plain language.")
    measured_by: Optional[str] = Field(
        None,
        validation_alias=AliasChoices("measured_by", "measured by"),
        description="How the value is obtained: an observable's name, an instrument or a procedure.",
    )

    @field_validator("name", mode="before")
    @classmethod
    def _normalise_name(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = re.sub(r"[\s\-]+", "_", v.strip())
            if not _NAME_RE.match(v):
                raise ValueError(
                    "name must start with a letter/underscore and contain only letters, digits, underscores"
                )
        return v

    def one_line(self) -> str:
        unit = f" [{self.unit}]" if self.unit else ""
        return f"{self.name}{unit}"


# --------------------------------------------------------------------------- #
# 1. Objective
# --------------------------------------------------------------------------- #
_DIRECTION_ALIASES = {
    "max": "maximize", "maximise": "maximize", "maximize": "maximize", "+": "maximize",
    "min": "minimize", "minimise": "minimize", "minimize": "minimize", "-": "minimize",
    "target": "target", "exact": "target", "match": "target", "=": "target",
}


class Target(Variable):
    """A quantifiable goal the optimiser will push on (maximise, minimise or hit a value)."""

    section: ClassVar[str] = "targets"

    direction: Literal["maximize", "minimize", "target"] = Field(
        "maximize", description="maximize, minimize, or hit a specific target value."
    )
    target_value: Optional[float] = Field(
        None, description="The value to hit when direction is 'target'."
    )
    threshold: Optional[float] = Field(
        None,
        description="Worst acceptable value. Becomes the reference point when trading off several targets.",
    )
    value: Optional[float] = Field(None, description="Current / baseline value, if known.")
    weight: float = Field(1.0, gt=0, description="Relative importance if objectives are scalarised.")

    @field_validator("direction", mode="before")
    @classmethod
    def _direction_alias(cls, v: Any) -> Any:
        if isinstance(v, str):
            return _DIRECTION_ALIASES.get(v.strip().lower(), v)
        return v

    @model_validator(mode="after")
    def _check(self) -> "Target":
        if self.direction == "target" and self.target_value is None:
            raise ValueError("direction 'target' requires target_value")
        return self

    def one_line(self) -> str:
        goal = {"maximize": "max", "minimize": "min"}.get(self.direction, f"= {self.target_value}")
        thr = f", threshold {self.threshold}" if self.threshold is not None else ""
        return f"{super().one_line()}  ({goal}{thr})"


class Constraint(Variable):
    """A 'hard no' on an outcome (e.g. cost <= 500) or on parameters (e.g. a + b <= 10)."""

    section: ClassVar[str] = "constraints"

    applies_to: Literal["outcome", "parameter"] = Field(
        "outcome",
        description="'outcome': limits a measured result. 'parameter': limits a combination of levers.",
    )
    lower_bound: Optional[float] = Field(None, description="Value must be >= this.")
    upper_bound: Optional[float] = Field(None, description="Value must be <= this.")
    expression: Optional[str] = Field(
        None,
        description="For parameter constraints: linear expression over parameter names, e.g. 'a + 2*b'.",
    )
    hard: bool = Field(True, description="Hard (never violate) or soft (strong preference)?")
    rationale: Optional[str] = Field(None, description="Why this limit exists.")

    @model_validator(mode="after")
    def _check(self) -> "Constraint":
        if self.lower_bound is None and self.upper_bound is None:
            raise ValueError("a constraint needs a lower_bound, an upper_bound, or both")
        if (
            self.lower_bound is not None
            and self.upper_bound is not None
            and self.lower_bound > self.upper_bound
        ):
            raise ValueError("lower_bound must be <= upper_bound")
        if self.applies_to == "parameter" and not self.expression:
            raise ValueError("parameter constraints need an expression, e.g. 'a + b'")
        return self

    def subject(self) -> str:
        return self.expression if self.applies_to == "parameter" and self.expression else self.name

    def as_inequalities(self) -> list[str]:
        out = []
        if self.lower_bound is not None:
            out.append(f"{self.subject()} >= {self.lower_bound}")
        if self.upper_bound is not None:
            out.append(f"{self.subject()} <= {self.upper_bound}")
        return out

    def one_line(self) -> str:
        kind = "hard" if self.hard else "soft"
        return f"{self.name}: {' and '.join(self.as_inequalities())}  ({kind}, {self.applies_to})"


# --------------------------------------------------------------------------- #
# 2. Levers
# --------------------------------------------------------------------------- #
class Parameter(Variable):
    """A lever we control: one dimension of the search space."""

    section: ClassVar[str] = "parameters"

    kind: Literal["continuous", "integer", "ordinal", "categorical"] = Field(
        "continuous", description="Variable type. GPs work best with continuous parameters."
    )
    bounds: Optional[tuple[float, float]] = Field(
        None, description="[low, high] for continuous/integer parameters, e.g. '1500, 5000'."
    )
    choices: Optional[list[str]] = Field(
        None, description="Allowed values for ordinal/categorical parameters (comma separated)."
    )
    log_scale: bool = Field(
        False, description="Search on a log scale? Useful when bounds span orders of magnitude."
    )
    value: Optional[float] = Field(None, description="Current / baseline setting, if any.")

    @model_validator(mode="after")
    def _check(self) -> "Parameter":
        if self.kind in ("continuous", "integer"):
            if self.bounds is None:
                raise ValueError(f"{self.kind} parameters need bounds [low, high]")
            lo, hi = self.bounds
            if lo >= hi:
                raise ValueError("bounds must be [low, high] with low < high")
            if self.log_scale and lo <= 0:
                raise ValueError("log_scale needs a strictly positive lower bound")
            if self.value is not None and not (lo <= self.value <= hi):
                raise ValueError("value (baseline) lies outside the bounds")
        else:
            if not self.choices or len(self.choices) < 2:
                raise ValueError(f"{self.kind} parameters need at least two choices")
            if self.log_scale:
                raise ValueError("log_scale only applies to continuous/integer parameters")
        return self

    def one_line(self) -> str:
        if self.kind in ("continuous", "integer"):
            rng = f"{self.bounds[0]} .. {self.bounds[1]}" + (" (log)" if self.log_scale else "")
        else:
            rng = "{" + ", ".join(self.choices or []) + "}"
        return f"{super().one_line()}  {self.kind} {rng}"


class Observable(Variable):
    """A sensor / data stream that tells us whether we are winning."""

    section: ClassVar[str] = "observables"

    noise_std: Optional[float] = Field(
        None, ge=0, description="Typical measurement noise (standard deviation, same units)."
    )
    cost_per_measurement: Optional[str] = Field(
        None, description="Cost of one reading (money, time, effort), free text."
    )
    latency: Optional[str] = Field(None, description="How long until a reading is available.")


# --------------------------------------------------------------------------- #
# 3. Context
# --------------------------------------------------------------------------- #
class Assumption(Variable):
    """Something we assume about the world, held fixed during optimisation."""

    section: ClassVar[str] = "environment"

    statement: str = Field(
        ..., description="The assumption in words, e.g. 'Interest rates remain at 5%'."
    )
    value: Optional[float] = Field(None, description="Assumed value, if numeric.")
    check: Optional[str] = Field(
        None, description="How will we notice if this stops being true?"
    )


# --------------------------------------------------------------------------- #
# 4. Uncertainty
# --------------------------------------------------------------------------- #
class RiskFactor(Variable):
    """A variable outside our control that may move the outcome."""

    section: ClassVar[str] = "uncertainties"

    expected_range: Optional[tuple[float, float]] = Field(
        None, description="Plausible [low, high] range, e.g. '10, 35'."
    )
    distribution: Optional[str] = Field(
        None, description="If known, e.g. 'normal(20, 3)' or 'uniform'."
    )
    observable_at_evaluation: bool = Field(
        False,
        description="Can we measure it when each experiment runs? (The optimiser can then take it into account.)",
    )
    impact: Optional[str] = Field(None, description="Which targets/constraints it affects, and how.")
    mitigation: Optional[str] = Field(None, description="How we reduce or hedge the risk.")

    @field_validator("expected_range")
    @classmethod
    def _range(cls, v):
        if v is not None and v[0] > v[1]:
            raise ValueError("expected_range must be [low, high]")
        return v


# --------------------------------------------------------------------------- #
# 5. Intent
# --------------------------------------------------------------------------- #
IntentPart = Literal["objective", "impact"]


class IntentRevision(BaseModel):
    timestamp: str = Field(default_factory=now_iso)
    part: IntentPart = "objective"
    statement: str
    source: str = "manual"


class Intent(BaseModel):
    """The semantic layer: the spirit of the goal, in words.

    Two levels, found by asking 'why' in two directions:
      objective  - narrower: what exactly must be achieved ("why this, specifically?")
      impact     - wider: the difference it makes, and for whom ("why does it matter?")
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    objective: str = Field(
        "",
        description="What exactly must be achieved. The focused goal: ask 'why this, specifically?'.",
    )
    impact: str = Field(
        "",
        description="The wider difference it makes, and for whom: ask 'why does it matter?'.",
    )
    stakeholders: list[str] = Field(
        default_factory=list, description="Who cares about the result (comma separated)."
    )
    success_looks_like: Optional[str] = Field(
        None, description="What does a genuinely good outcome look like, beyond the numbers?"
    )
    anti_goals: list[str] = Field(
        default_factory=list,
        description="Ways the numbers could be hit while the spirit is missed (Goodhart guard).",
    )
    history: list[IntentRevision] = Field(default_factory=list, json_schema_extra=NO_PROMPT)

    @model_validator(mode="before")
    @classmethod
    def _migrate_statement(cls, data: Any) -> Any:
        # files from before the objective/impact split had a single 'statement'
        if isinstance(data, dict) and "statement" in data:
            data = dict(data)
            statement = data.pop("statement")
            data.setdefault("objective", statement or "")
        return data

    def revise(self, part: IntentPart, statement: str, source: str = "manual") -> bool:
        """Change the objective or impact, keeping every version in history.

        Returns True if something changed.
        """
        statement = statement.strip()
        if not statement or statement == getattr(self, part):
            return False
        self.history.append(IntentRevision(part=part, statement=statement, source=source))
        setattr(self, part, statement)
        return True


# --------------------------------------------------------------------------- #
# Execution (the experiment budget)
# --------------------------------------------------------------------------- #
class ExecutionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    evaluation_budget: Optional[int] = Field(
        None, gt=0, description="Total number of experiments / evaluations you can afford."
    )
    batch_size: int = Field(1, ge=1, description="How many evaluations can run in parallel.")
    initial_design_size: Optional[int] = Field(
        None, ge=0, description="Spread-out exploratory experiments before optimising starts (rule of thumb: 2*(d+1))."
    )
    cost_per_evaluation: Optional[str] = Field(None, description="Cost of one experiment (free text).")
    time_per_evaluation: Optional[str] = Field(None, description="Duration of one experiment.")
    noise_level: Literal["unknown", "none", "low", "medium", "high"] = Field(
        "unknown", description="How repeatable is one experiment?"
    )
    existing_data: Optional[str] = Field(
        None, description="Path or description of historical data that could seed the GP."
    )


# --------------------------------------------------------------------------- #
# Refinement records (results of question frameworks)
# --------------------------------------------------------------------------- #
class QA(BaseModel):
    question: str
    answer: str


class RefinementRecord(BaseModel):
    framework: str
    focus: Optional[str] = None
    timestamp: str = Field(default_factory=now_iso)
    qa: list[QA] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list, description="Changes made to the project.")
    summary: Optional[str] = None


# --------------------------------------------------------------------------- #
# The project
# --------------------------------------------------------------------------- #
SECTIONS: dict[str, type[Variable]] = {
    "targets": Target,
    "constraints": Constraint,
    "parameters": Parameter,
    "observables": Observable,
    "environment": Assumption,
    "uncertainties": RiskFactor,
}

PILLARS: list[tuple[str, list[str]]] = [
    ("Intent (Why)", ["intent"]),
    ("Targets (What)", ["targets", "constraints"]),
    ("Levers (How)", ["parameters", "observables"]),
    ("Context (Where)", ["environment"]),
    ("Uncertainty (What if)", ["uncertainties"]),
    ("Execution", ["execution"]),
]


class ProjectDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    name: str = "untitled_project"
    description: Optional[str] = None
    created: str = Field(default_factory=now_iso)
    modified: str = Field(default_factory=now_iso)

    intent: Intent = Field(default_factory=Intent)
    targets: list[Target] = Field(default_factory=list)
    constraints: list[Constraint] = Field(default_factory=list)
    parameters: list[Parameter] = Field(default_factory=list)
    observables: list[Observable] = Field(default_factory=list)
    environment: list[Assumption] = Field(default_factory=list)
    uncertainties: list[RiskFactor] = Field(default_factory=list)
    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)

    refinements: list[RefinementRecord] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_names(self) -> "ProjectDefinition":
        for section in SECTIONS:
            names = [item.name for item in getattr(self, section)]
            dupes = {n for n in names if names.count(n) > 1}
            if dupes:
                raise ValueError(f"duplicate names in {section}: {sorted(dupes)}")
        return self

    # ---- item access ------------------------------------------------------ #
    @staticmethod
    def _section_cls(section: str) -> type[Variable]:
        if section not in SECTIONS:
            raise KeyError(f"unknown section '{section}'. Choose from {list(SECTIONS)}")
        return SECTIONS[section]

    def items(self, section: str) -> list[Variable]:
        self._section_cls(section)
        return getattr(self, section)

    def names(self, section: str) -> list[str]:
        return [i.name for i in self.items(section)]

    def get(self, section: str, name: str) -> Variable:
        for item in self.items(section):
            if item.name == name:
                return item
        raise KeyError(f"no '{name}' in {section}")

    def add(self, section: str, item: Variable | dict | None = None, **fields) -> Variable:
        """Add an item, e.g. ``project.add("parameters", name="x", bounds=(0, 1))``."""
        cls = self._section_cls(section)
        if item is None:
            item = fields
        if isinstance(item, dict):
            item = cls.model_validate(item)
        if not isinstance(item, cls):
            raise TypeError(f"{section} holds {cls.__name__}, got {type(item).__name__}")
        if item.name in self.names(section):
            raise ValueError(f"'{item.name}' already exists in {section}")
        self.items(section).append(item)
        self.touch()
        return item

    def replace(self, section: str, name: str, item: Variable) -> Variable:
        items = self.items(section)
        idx = self.names(section).index(name)
        if item.name != name and item.name in self.names(section):
            raise ValueError(f"'{item.name}' already exists in {section}")
        items[idx] = item
        self.touch()
        return item

    def update(self, section: str, name: str, **changes) -> Variable:
        """Change fields of an item; the whole item is re-validated."""
        old = self.get(section, name)
        new = type(old).model_validate({**old.model_dump(), **changes})
        return self.replace(section, name, new)

    def remove(self, section: str, name: str) -> Variable:
        item = self.get(section, name)
        self.items(section).remove(item)
        self.touch()
        return item

    def touch(self) -> None:
        self.modified = now_iso()

    # ---- persistence ------------------------------------------------------ #
    def to_json(self, indent: int = 2) -> str:
        return self.model_dump_json(indent=indent, exclude_none=False)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.write_text(self.to_json(), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "ProjectDefinition":
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))

    # ---- views ------------------------------------------------------------ #
    def summary(self) -> str:
        lines = [f"Project: {self.name}"]
        if self.description:
            lines.append(f"  {self.description}")
        for pillar, sections in PILLARS:
            lines.append(f"\n{pillar}")
            for s in sections:
                if s == "intent":
                    lines.append(f"  objective: {self.intent.objective or '(not set)'}")
                    lines.append(f"  impact   : {self.intent.impact or '(not set)'}")
                    if self.intent.anti_goals:
                        lines.append(f"  anti-goals: {'; '.join(self.intent.anti_goals)}")
                elif s == "execution":
                    e = self.execution
                    lines.append(
                        f"  budget={e.evaluation_budget} batch={e.batch_size} "
                        f"initial={e.initial_design_size} noise={e.noise_level}"
                    )
                else:
                    items = self.items(s)
                    lines.append(f"  {s} ({len(items)})")
                    lines += [f"    - {i.one_line()}" for i in items]
        if self.refinements:
            lines.append(f"\nRefinement sessions: {len(self.refinements)}")
        return "\n".join(lines)

    def check(self):
        """Readiness report for optimisation (see :mod:`project_coach.validation`)."""
        from .validation import check_readiness

        return check_readiness(self)

    def to_optimiser_spec(self) -> dict:
        """A tool-neutral (Ax-flavoured) dict describing the optimisation problem."""
        from .export import to_optimiser_spec

        return to_optimiser_spec(self)
