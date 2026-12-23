"""Describe a pydantic model as a form, for graphical front ends.

``form_fields(cls)`` lists what to show; ``build(cls, values)`` turns what the
user entered into a validated model, or into readable errors per field. The TUI
and the Streamlit app both use it, so a field added to a model appears in both.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional, get_args, get_origin

from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticUndefined

from .forms import _fmt, _unwrap_optional, promptable_fields
from .models import Constraint, Parameter, Target

Kind = Literal["text", "longtext", "number", "bool", "choice", "list", "range"]

# Free text that usually needs more than a few words.
LONG_TEXT = {
    "objective", "impact", "success_looks_like", "description", "statement",
    "rationale", "mitigation", "check", "existing_data",
}

# Fields that only make sense for some answers to another field.
_NUMERIC = ("continuous", "integer")
RELEVANT: dict[tuple[type, str], Callable[[dict], bool]] = {
    (Target, "target_value"): lambda v: v.get("direction") == "target",
    (Constraint, "expression"): lambda v: v.get("applies_to") == "parameter",
    (Parameter, "bounds"): lambda v: v.get("kind") in _NUMERIC,
    (Parameter, "log_scale"): lambda v: v.get("kind") in _NUMERIC,
    (Parameter, "choices"): lambda v: v.get("kind") not in _NUMERIC,
    (Parameter, "value"): lambda v: v.get("kind") in _NUMERIC,
}

LABELS = {
    "measured_by": "Measured by",
    "hard": "Hard limit (never violate)",
    "log_scale": "Search on a log scale",
    "observable_at_evaluation": "Measurable when each experiment runs",
    "value": "Current value",
}


@dataclass
class FormField:
    name: str
    label: str
    kind: Kind
    help: str
    required: bool
    default: Any  # in form terms: str, bool, list[str] or (low, high) strings
    choices: list[str] = field(default_factory=list)


def _kind(name: str, annotation: Any) -> tuple[Kind, list[str]]:
    base, _ = _unwrap_optional(annotation)
    origin = get_origin(base)
    if origin is Literal:
        return "choice", [str(c) for c in get_args(base)]
    if base is bool:
        return "bool", []
    if origin is tuple:
        return "range", []
    if origin is list:
        return "list", []
    if base in (int, float):
        return "number", []
    return ("longtext" if name in LONG_TEXT else "text"), []


def _to_form(kind: Kind, value: Any) -> Any:
    """Model value -> what a form widget holds."""
    if value is PydanticUndefined:
        value = None
    if kind == "bool":
        return bool(value)
    if kind == "list":
        return [str(v) for v in value or []]
    if kind == "range":
        return tuple(_fmt(v) or "" for v in value) if value else ("", "")
    return _fmt(value) or ""


def form_fields(cls: type[BaseModel]) -> list[FormField]:
    out = []
    for name, f in promptable_fields(cls):
        kind, choices = _kind(name, f.annotation)
        out.append(
            FormField(
                name=name,
                label=LABELS.get(name, name.replace("_", " ").capitalize()),
                kind=kind,
                help=(f.description or "").replace("(comma separated)", "(one per line)"),
                required=f.is_required(),
                default=_to_form(kind, f.default),
                choices=choices,
            )
        )
    return out


def initial_values(
    cls: type[BaseModel], existing: BaseModel | None = None, preset: dict | None = None
) -> dict[str, Any]:
    data = existing.model_dump() if existing is not None else {}
    data.update(preset or {})
    return {
        f.name: _to_form(f.kind, data[f.name]) if data.get(f.name) is not None else f.default
        for f in form_fields(cls)
    }


def visible_fields(cls: type[BaseModel], values: dict, initial: dict | None = None) -> set[str]:
    """Names of the fields worth showing for the current answers.

    A field that already held a value when the form opened stays visible, so
    stored data is never hidden or dropped behind the user's back.
    """
    out = set()
    for f in form_fields(cls):
        rule = RELEVANT.get((cls, f.name))
        stored = initial is not None and initial.get(f.name) != f.default
        if rule is None or rule(values) or stored:
            out.add(f.name)
    return out


def build(
    cls: type[BaseModel],
    values: dict[str, Any],
    existing: BaseModel | None = None,
    visible: set[str] | None = None,
    taken: Optional[list[str]] = None,
) -> tuple[BaseModel | None, dict[str, str]]:
    """Validate form values. Returns ``(model, {})`` or ``(None, errors)``.

    Errors are keyed by field name; whole-model rules are under ``""``.
    """
    fields = {f.name: f for f in form_fields(cls)}
    # start from the existing model so fields the form doesn't show (e.g. history) survive
    payload = existing.model_dump() if existing is not None else {}
    errors: dict[str, str] = {}
    for name, f in fields.items():
        payload.pop(name, None)
        if visible is not None and name not in visible:
            continue
        v = values.get(name, f.default)
        if f.kind == "bool":
            payload[name] = bool(v)
        elif f.kind == "list":
            items = [s.strip() for s in v if s.strip()]
            if items:
                payload[name] = items
        elif f.kind == "range":
            lo, hi = (str(x or "").strip() for x in v)
            if lo and hi:
                payload[name] = [lo, hi]
            elif lo or hi:
                errors[name] = "Give both a low and a high value."
        else:
            text = str(v or "").strip()
            if text:
                payload[name] = text
            elif f.required:
                errors[name] = "This is needed."
    if errors:
        return None, errors
    try:
        item = cls.model_validate(payload)
    except ValidationError as exc:
        for err in exc.errors():
            loc = str(err["loc"][0]) if err["loc"] else ""
            key = loc if loc in fields else ""
            msg = err["msg"].removeprefix("Value error, ")
            errors[key] = f"{errors[key]}; {msg}" if key in errors else msg
        return None, errors
    if taken and getattr(item, "name", None) in taken:
        return None, {"name": f"'{item.name}' is already used in this section."}
    return item, {}
