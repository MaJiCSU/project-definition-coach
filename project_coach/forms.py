"""Fill in any pydantic model by asking one question per field.

Questions are generated from the model itself (field names, types, defaults and
``Field(description=...)``), so adding a field to a model automatically adds
a question. If pydantic rejects the answers, only the offending fields are
asked again (or every field, for whole-model rules such as 'low < high').
"""

from __future__ import annotations

import types
from typing import Any, Literal, Optional, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from .prompter import CLEAR, Prompter


def _unwrap_optional(ann: Any) -> tuple[Any, bool]:
    if get_origin(ann) in (Union, types.UnionType):
        args = [a for a in get_args(ann) if a is not type(None)]
        if len(args) < len(get_args(ann)):
            return (args[0] if len(args) == 1 else Union[tuple(args)]), True
    return ann, False


def promptable_fields(cls: type[BaseModel]) -> list[tuple[str, FieldInfo]]:
    out = []
    for name, f in cls.model_fields.items():
        extra = f.json_schema_extra if isinstance(f.json_schema_extra, dict) else {}
        if extra.get("prompt", True):
            out.append((name, f))
    return out


def _fmt(value: Any) -> Optional[str]:
    if value is None or value is PydanticUndefined:
        return None
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value) if value else None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def prompt_field(io: Prompter, name: str, field: FieldInfo, current: Any) -> Any:
    """Ask for one field. Returns a raw value for pydantic to validate."""
    base, optional = _unwrap_optional(field.annotation)
    origin = get_origin(base)
    label = name.replace("_", " ")
    if field.is_required():
        label += " (required)"
    help_ = field.description

    if origin is Literal:
        choices = [str(c) for c in get_args(base)]
        default = _fmt(current) if current is not None else None
        io.say(f"{label}: {help_ or ''}")
        return io.choose(f"  {name}", choices, default=default, help=help_)

    if base is bool:
        return io.confirm(label, default=bool(current), help=help_)

    if origin in (list, tuple):
        raw = io.ask(label, default=_fmt(current), help=help_)
        if raw == CLEAR or raw == "":
            return None if optional else []
        return [part.strip() for part in raw.split(",") if part.strip()]

    raw = io.ask(label, default=_fmt(current), help=help_)
    if raw == CLEAR or raw == "":
        return None
    return raw


def prompt_model(
    io: Prompter,
    cls: type[BaseModel],
    existing: BaseModel | None = None,
    preset: dict | None = None,
    title: str | None = None,
    taken: list[str] | None = None,
) -> BaseModel:
    """Interactively build (or edit) an instance of ``cls``.

    ``existing``: an instance whose values become the defaults (edit mode).
    ``preset``: values to pre-fill, e.g. ``{"name": "ambient_temp"}``.
    ``taken``: names already in use, for front ends that check them in the form.

    A prompter with an ``ask_model`` method gets the whole form in one go
    instead of one question per field.
    """
    if hasattr(io, "ask_model"):
        return io.ask_model(cls, existing=existing, preset=preset, title=title, taken=taken)
    data: dict[str, Any] = existing.model_dump() if existing is not None else {}
    data.update(preset or {})
    fields = promptable_fields(cls)

    io.say(f"--- {title or cls.__name__} ---  (Enter keeps [value], ~ clears, ? help, ! cancel)")
    if cls.__doc__:
        io.say(cls.__doc__.strip().splitlines()[0])

    to_ask = [n for n, _ in fields]
    while True:
        for name, f in fields:
            if name not in to_ask:
                continue
            current = data.get(name)
            if current is None and f.default not in (None, PydanticUndefined):
                current = f.default
            data[name] = prompt_field(io, name, f, current)
        # a cleared field that has a non-empty default falls back to that default
        payload = {
            k: v
            for k, v in data.items()
            if not (v is None and k in cls.model_fields and cls.model_fields[k].default not in (None, PydanticUndefined))
            and not (v is None and k in cls.model_fields and cls.model_fields[k].default_factory is not None)
        }
        try:
            return cls.model_validate(payload)
        except ValidationError as exc:
            io.say("That doesn't validate yet:")
            bad = set()
            for err in exc.errors():
                loc = err["loc"][0] if err["loc"] else None
                where = f"{loc}: " if loc else ""
                io.say(f"  - {where}{err['msg'].removeprefix('Value error, ')}")
                if loc in cls.model_fields:
                    bad.add(loc)
            # field-level errors: re-ask those fields; model-level rules: re-ask all
            to_ask = [n for n, _ in fields if n in bad] or [n for n, _ in fields]
            io.say("Please revise (Enter keeps the current value).")
