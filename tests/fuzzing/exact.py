"""
Equality that `==` doesn't give: `exact(value)` is a key that two values share only when they are the same in every
way a file could change them. `==` calls aware datetimes at one instant with different offsets equal, `Decimal("1.10")`
and `Decimal("1.1")`, `-0.0` and `0.0`, `1` and `True`; `exact` tells each pair apart: the type of every value, a
datetime's or time's offset (and whether it has a zone), a `Decimal`'s digits and exponent, a float's sign (a NaN is
equal to a NaN). It goes into dataclasses (field by field), lists, tuples and dictionaries (the order of a dictionary's
keys is not looked at).

`holds(value, raw, kind)` says whether a loaded value is what a generator's raw value says, by its `Kind`.
"""
from dataclasses import fields, is_dataclass
from datetime import datetime, time
from decimal import Decimal
from enum import Enum
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin
import math

from enforced.data_types import SecretStr

from .strategies import Kind, Schema


def exact(value: Any) -> Any:
    """A hashable key of the value: equal keys, the same value in every way a file could change it."""
    kind = type(value)
    if isinstance(value, SecretStr):
        return (kind, value.get_secret_value())
    if is_dataclass(value) and not isinstance(value, type):
        return (kind, tuple((each.name, exact(getattr(value, each.name))) for each in fields(value)))
    if isinstance(value, float):
        return (kind, "nan") if math.isnan(value) else (kind, value, math.copysign(1.0, value))
    if isinstance(value, Decimal):
        return (kind, value.as_tuple())
    if isinstance(value, (datetime, time)):
        #* `==` compares aware ones by the instant: the wall time, the zone's presence and its offset each count here.
        return (kind, value.replace(tzinfo = None), value.tzinfo is not None, value.utcoffset())
    if isinstance(value, Enum):
        return (kind, value.name)
    if isinstance(value, dict):
        return (kind, frozenset((exact(key), exact(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return (kind, tuple(exact(item) for item in value))
    return (kind, value)


def holds(value: Any, raw: Any, kind: Kind) -> str | None:
    """
    None where the loaded `value` is what the generator's `raw` value of that kind says; else what differs. Exact
    (`exact`) where the raw value already has the field's type; a `SecretStr` from its text; a section field by field
    (a key the raw data leaves out: its default, as known to the generator).
    """
    if kind.shape == "optional":
        if raw is None:
            return None if value is None else f"{value!r} for None"
        assert kind.inner is not None
        return holds(value, raw, kind.inner)
    if kind.shape == "section":
        assert kind.schema is not None
        return section_holds(value, raw, kind.schema)
    if kind.shape in ("list", "tuple", "dict", "sections"):
        how = kind.how if kind.shape == "sections" else kind.shape
        inner = kind.inner
        assert inner is not None
        wanted = {"list": list, "tuple": tuple, "dict": dict}[how]
        if type(value) is not wanted or len(value) != len(raw):
            return f"{value!r} for {raw!r}"
        if how == "dict":
            if {exact(key) for key in value} != {exact(key) for key in raw}:
                return f"keys {list(value)!r} for {list(raw)!r}"
            pairs = [(value[key], raw[key], repr(key)) for key in raw]
        else:
            pairs = [(item, raw_item, str(index)) for index, (item, raw_item) in enumerate(zip(value, raw))]
        for item, raw_item, where in pairs:
            differs = holds(item, raw_item, inner)
            if differs is not None:
                return f"[{where}]: {differs}"
        return None
    if kind.secret:
        if type(value) is not SecretStr or value.get_secret_value() != raw:
            return f"a {type(value).__name__} for a secret's text"
        return None
    if _is_of(raw, kind.annotation):
        return None if exact(value) == exact(raw) else f"{value!r} for {raw!r}"
    return None                                         # a coercion the generator doesn't know: not judged here


def _is_of(raw: Any, annotation: Any) -> bool:
    """Whether a raw value already has a scalar annotation's type (a class, a `Literal`, `Annotated`, a union): nothing to coerce."""
    origin = get_origin(annotation)
    if origin is Annotated:
        return _is_of(raw, get_args(annotation)[0])
    if origin is Literal:
        return any(type(raw) is type(member) and raw == member for member in get_args(annotation))
    if origin in (Union, UnionType):
        return any(_is_of(raw, member) for member in get_args(annotation))
    if isinstance(annotation, type):
        return isinstance(raw, annotation) and not (isinstance(raw, bool) and annotation is not bool)
    return False


def section_holds(value: Any, raw: dict[str, Any], schema: Schema) -> str | None:
    """`holds` for a section: an instance of the schema's class, each field what the raw data (or its default) says."""
    if type(value) is not schema.cls:
        return f"a {type(value).__name__} for {schema.cls.__name__}"
    for spec in schema.fields:
        given = raw[spec.key] if spec.key in raw else spec.default
        differs = holds(getattr(value, spec.name), given, spec.kind)
        if differs is not None:
            return f"{spec.key}: {differs}"
    return None
