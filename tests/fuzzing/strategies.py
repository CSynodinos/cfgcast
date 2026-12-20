"""
Schemas and data for the fuzz tests. A schema is a generated configuration class (`Schema`: the class, and what the
generator knows of each field), its fields of every kind a configuration may have: the scalars, `SecretStr`, dates and
times (aware ones too), `timedelta`, enums, `Decimal`, `UUID`, paths, `Literal`, `Annotated`, unions, lists / tuples /
dictionaries of them (nested too: `list[list[int]]`), `| None`, sections (configurations and plain dataclasses) and
lists / tuples / dictionaries of sections; with options (`strict`, `frozen`, `keys`, `field(key = ..., doc = ...)`)
and inheritance.

Data for a schema is valid (`data_for`), or one or more mistakes away (`faulty`: a key dropped, a key the schema
doesn't have, a wrong value, a section where a value belongs and a value where a section belongs, at any depth: an
item of a list or a dictionary too), with the problems a load must report. Most bugs are a step from valid data, so
that is where most of the data is.

`schemas(leaves = ...)` takes other scalars: `MARKED_LEAVES` (every secret starts with `SECRET_MARK`, so an oracle
knows what to look for), `TYPED_LEAVES` (with an int `Literal`, which only typed data holds: enforced reads no int
`Literal` from text, so they are kept out of the default, whose data goes through every format).
"""
from collections.abc import Callable, Sequence
from dataclasses import MISSING, Field, dataclass, make_dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID
import itertools
import keyword

from hypothesis import strategies as st
from enforced.data_types import SecretStr

from cfgcast import Config, field

from . import apps
from .apps import SECRET_MARK, Colour, Level, make_class


# ── leaves ──────────────────────────────────────────────────────────────────

#* Any text a file holds: every character but a lone surrogate (no UTF-8 file has one).
TEXT: st.SearchStrategy[str] = st.text(alphabet = st.characters(exclude_categories = ("Cs",)), max_size = 10)
#* The time zones a file can write: none, UTC, and offsets in whole minutes (TOML and ISO 8601 have no seconds).
ZONES: st.SearchStrategy[timezone | None] = st.one_of(
    st.none(),
    st.just(timezone.utc),
    st.integers(min_value = -23 * 60 - 59, max_value = 23 * 60 + 59).map(lambda minutes: timezone(timedelta(minutes = minutes))),
    )
#* A path as text writes it back on every system: parts of plain letters.
PATHS: st.SearchStrategy[Path] = st.lists(st.from_regex(r"[a-z0-9_][a-z0-9_.-]{0,5}", fullmatch = True), min_size = 1, max_size = 3).map(
    lambda parts: Path(*parts)
    )


@dataclass(frozen = True, eq = False)
class Kind:
    """
    What a field may be: its annotation, the values it holds once loaded (`values`; a section's as the dictionary
    of its data), and how it is made of others.

    `shape` is `"value"` (a scalar), `"list"` / `"tuple"` / `"dict"` (of `inner`), `"optional"` (`inner | None`),
    `"section"` (one, `schema`) or `"sections"` (`how` of `schema`: `"list"`, `"tuple"`, `"dict"`).
    `faultable`: a scalar that refuses both `WRONG_TEXT` and a dictionary, with one problem each.
    `textual`: read from text too (ini, a variable); an int `Literal` is not.
    """
    label: str
    annotation: Any
    values: st.SearchStrategy[Any]
    shape: str = "value"
    inner: "Kind | None" = None
    schema: "Schema | None" = None
    how: str = ""
    secret: bool = False
    faultable: bool = False
    textual: bool = True

    def __repr__(self) -> str:
        return self.label


LEAVES: list[Kind] = [
    Kind("str", str, TEXT),
    Kind("int", int, st.integers(), faultable = True),
    Kind("float", float, st.floats(allow_nan = False), faultable = True),
    Kind("bool", bool, st.booleans(), faultable = True),
    Kind("SecretStr", SecretStr, TEXT, secret = True),
    Kind("date", date, st.dates(), faultable = True),
    Kind("datetime", datetime, st.datetimes(timezones = ZONES), faultable = True),
    Kind("time", time, st.times(), faultable = True),
    Kind("timedelta", timedelta, st.timedeltas(), faultable = True),
    Kind("Colour", Colour, st.sampled_from(Colour), faultable = True),
    Kind("Level", Level, st.sampled_from(Level), faultable = True),
    Kind("Decimal", Decimal, st.decimals(allow_nan = False, allow_infinity = False), faultable = True),
    Kind("Path", Path, PATHS),
    Kind("UUID", UUID, st.uuids(), faultable = True),
    Kind("time (aware)", time, st.times(timezones = ZONES), faultable = True),
    Kind("Literal[str]", Literal["low", "high-er", "a b"], st.sampled_from(["low", "high-er", "a b"]), faultable = True),
    Kind("Annotated[int, >= 0]", Annotated[int, lambda value: value >= 0], st.integers(min_value = 0), faultable = True),
    Kind("int | float", int | float, st.one_of(st.integers(), st.floats(allow_nan = False)), faultable = True),
    Kind("Colour | int", Colour | int, st.one_of(st.sampled_from(Colour), st.integers()), faultable = True),
    ]
#* Every secret marked: an oracle looks for the marker in whatever is shown.
MARKED_LEAVES: list[Kind] = [
    Kind(kind.label, kind.annotation, TEXT.map(lambda tail: SECRET_MARK + tail), secret = True) if kind.secret else kind
    for kind in LEAVES
    ]
#* With an int `Literal`: data as typed values only (`from_dict`, JSON, TOML, YAML), never text.
TYPED_LEAVES: list[Kind] = [*LEAVES, Kind("Literal[int]", Literal[1, 2, 30], st.sampled_from([1, 2, 30]), faultable = True, textual = False)]
#* What a nested container holds: plain scalars (a list of lists of them, a dictionary of lists).
_SIMPLE: list[Kind] = [kind for kind in LEAVES if kind.label in ("int", "str", "bool")]
#* The text a faultable scalar never takes: no number, date, enum value or boolean starts with a NUL.
WRONG_TEXT = "\x00 no value"


def containers(of: st.SearchStrategy[Kind], hows: Sequence[str] = ("list", "tuple", "dict", "optional")) -> st.SearchStrategy[Kind]:
    """A list, a tuple or a dictionary of a kind, or the kind `| None` (those of `hows`)."""
    def made(pair: tuple[str, Kind]) -> Kind:
        how, inner = pair
        if how == "list":
            return Kind(f"list[{inner.label}]", list[inner.annotation], st.lists(inner.values, max_size = 3), "list", inner, secret = inner.secret, textual = inner.textual)
        if how == "tuple":
            return Kind(f"tuple[{inner.label}, ...]", tuple[inner.annotation, ...], st.lists(inner.values, max_size = 3).map(tuple), "tuple", inner, secret = inner.secret, textual = inner.textual)
        if how == "dict":
            return Kind(f"dict[str, {inner.label}]", dict[str, inner.annotation], st.dictionaries(TEXT, inner.values, max_size = 3), "dict", inner, secret = inner.secret, textual = inner.textual)
        return Kind(f"{inner.label} | None", inner.annotation | None, st.one_of(st.none(), inner.values), "optional", inner, secret = inner.secret, textual = inner.textual)

    return st.tuples(st.sampled_from(list(hows)), of).map(made)


@cache
def value_kinds(leaves: tuple[Kind, ...]) -> st.SearchStrategy[Kind]:
    """The kind of a value field made of these scalars: one mostly, a container of one, now and then nested containers."""
    return st.one_of(
        st.sampled_from(leaves),
        st.sampled_from(leaves),
        containers(st.sampled_from(leaves)),
        containers(containers(st.sampled_from(_SIMPLE), ("list", "dict")), ("list", "dict")),
        )


VALUE_KINDS: st.SearchStrategy[Kind] = value_kinds(tuple(LEAVES))


# ── schemas ─────────────────────────────────────────────────────────────────

@dataclass(eq = False)
class FieldSpec:
    """A field of a generated class: its Python name, its key in a file, its kind, and its default (`MISSING` for none)."""
    name: str
    key: str
    kind: Kind
    default: Any = MISSING
    own_key: str | None = None                          # what `field(key = ...)` says: it wins over the class's style

    @property
    def required(self) -> bool:
        return self.default is MISSING


@dataclass(eq = False)
class Schema:
    """A generated configuration class and what the generator knows of it: its fields (inherited ones too), its options."""
    cls: type
    fields: list[FieldSpec]
    strict: bool = True
    frozen: bool = True
    keys: str | None = None
    base: "Schema | None" = None
    plain: bool = False                                 # a plain dataclass (a section only): no options of its own

    def __repr__(self) -> str:
        own = ", ".join(f"{spec.name}{'' if spec.key == spec.name else f' ({spec.key!r})'}: {spec.kind.label}"
                        f"{'' if spec.required else ' = ...'}" for spec in self.fields)
        options = "a plain dataclass" if self.plain else f"strict = {self.strict}, frozen = {self.frozen}"
        return f"{self.cls.__name__}({options}{', below ' + self.base.cls.__name__ if self.base else ''}){{{own}}}"

    def walk(self) -> "list[Schema]":
        """This schema and every one below it."""
        found = [self]
        for spec in self.fields:
            if spec.kind.schema is not None:
                found += spec.kind.schema.walk()
            inner = spec.kind.inner
            if inner is not None and inner.schema is not None:
                found += inner.schema.walk()
        return found

    def has(self, predicate: Callable[[Kind], bool]) -> bool:
        """Whether a field of this schema or one below it is of a kind `predicate` says."""
        def kinds(kind: Kind) -> list[Kind]:
            return [kind, *(kinds(kind.inner) if kind.inner is not None else [])]
        return any(predicate(kind) for schema in self.walk() for spec in schema.fields for kind in kinds(spec.kind))

    @property
    def textual(self) -> bool:
        """Whether every value of it can be read from text (ini, a variable): no int `Literal` anywhere."""
        return not self.has(lambda kind: not kind.textual)


#* Field names: Python names, never a keyword, never a member of every configuration, never `__` (the variables' separator).
NAMES: st.SearchStrategy[str] = st.from_regex(r"[a-z][a-z0-9]{0,5}(_[a-z0-9]{1,3})?_?", fullmatch = True).filter(
    lambda name: not keyword.iskeyword(name.rstrip("_")) and not keyword.iskeyword(name) and name not in ("load", "from_dict", "self")
    )
#* A key a field names itself (`field(key = ...)`): kebab-case and dotted ones too.
KEYS: st.SearchStrategy[str] = st.from_regex(r"[a-z][a-z0-9]{0,4}([-.][a-z0-9]{1,3})?", fullmatch = True)
#* A field's `doc` (`field(doc = ...)`): what a template writes as a comment, line breaks, `#` and control characters
#* too (a template escapes one: `# a\x08b`; found 2026-12-20, TOML and YAML refused the comment).
_DOC_TEXT: st.SearchStrategy[str] = st.text(alphabet = st.characters(exclude_categories = ("Cs",)), max_size = 10)
DOCS: st.SearchStrategy[str | None] = st.one_of(st.none(), st.none(), st.none(), _DOC_TEXT.filter(str.strip))


def _styled(name: str, keys: str | None) -> str:
    """The key of a field's name in a class's style (the README's rule, written again here: an oracle can't ask the library)."""
    return name.rstrip("_").replace("_", "-") if keys == "kebab-case" else name


def _default(draw: st.DrawFn, kind: Kind) -> tuple[Any, Any]:
    """`(the default the generator knows, what the class body says)`; `(MISSING, MISSING)` for a required field."""
    if kind.shape == "optional" and draw(st.booleans()):
        return None, None
    if kind.shape in ("list", "tuple", "dict") and draw(st.integers(0, 3)) == 0:
        empty = {"list": list, "tuple": tuple, "dict": dict}[kind.shape]
        return empty(), field(default_factory = empty)
    if kind.shape == "value" and draw(st.integers(0, 2)) == 0:
        value = draw(kind.values)
        return value, value
    return MISSING, MISSING


def kinds(depth: int, leaves: Sequence[Kind] = LEAVES) -> st.SearchStrategy[Kind]:
    """The kind of a field at this depth: values mostly, sections (one, several, `| None`) while deep enough."""
    values = value_kinds(tuple(leaves))
    if depth >= 2:
        return values
    return st.one_of(values, values, values, section_kinds(depth + 1, leaves))


def section_kinds(depth: int, leaves: Sequence[Kind] = LEAVES) -> st.SearchStrategy[Kind]:
    """
    A field of sections: one, `| None`, or a list, tuple or dictionary of them, each of a schema generated for it (a
    configuration, or now and then a plain dataclass).
    """
    def made(pair: tuple[str, "Schema"]) -> Kind:
        how, schema = pair
        one = Kind(schema.cls.__name__, schema.cls, data_for(schema), "section", schema = schema)
        if how == "one":
            return one
        if how == "optional":
            return Kind(f"{one.label} | None", schema.cls | None, st.one_of(st.none(), one.values), "optional", one)
        annotation = {"list": list[schema.cls], "tuple": tuple[schema.cls, ...], "dict": dict[str, schema.cls]}[how]
        values = st.lists(one.values, max_size = 2)
        values = {"list": values, "tuple": values.map(tuple), "dict": st.dictionaries(TEXT, one.values, max_size = 2)}[how]
        return Kind(f"{how}[{one.label}]", annotation, values, "sections", one, schema = schema, how = how)

    below = st.one_of(schemas(depth = depth, leaves = leaves), schemas(depth = depth, leaves = leaves), plain_schemas(depth, leaves))
    return st.tuples(st.sampled_from(["one", "one", "optional", "list", "tuple", "dict"]), below).map(made)


_PLAIN_COUNT = itertools.count()


@st.composite
def plain_schemas(draw: st.DrawFn, depth: int, leaves: Sequence[Kind] = LEAVES) -> Schema:
    """
    A plain `@dataclass` (keyword only) as a section: no options, its keys its names unless `field(key = ...)` says
    one. Registered in `apps` by its name, as a generated configuration is, so an error that names it pickles.
    """
    own = draw(_fields(depth, None, frozenset(), 4, leaves))
    name = f"Plain{next(_PLAIN_COUNT)}"
    cls = make_dataclass(
        name,
        [(entry.name, entry.kind.annotation) if entry.written_field() is MISSING else (entry.name, entry.kind.annotation, entry.written_field())
         for entry in own],
        kw_only = True,
        module = apps.__name__,
        )
    cls.__qualname__ = name
    apps._MADE[name] = cls
    specs = [FieldSpec(entry.name, entry.key, entry.kind, entry.known, entry.own_key) for entry in own]
    return Schema(cls, specs, True, False, None, None, plain = True)


@dataclass(eq = False)
class _Drawn:
    """A field drawn for a class: its name, key, kind, the default known, the default written, the key and doc it names."""
    name: str
    key: str
    kind: Kind
    known: Any
    written: Any
    own_key: str | None
    doc: str | None

    def written_field(self) -> Any:
        """What the class body says: `field(...)` where it names a key or a doc, else the default (`MISSING`: none)."""
        if self.own_key is None and self.doc is None:
            return self.written
        said: dict[str, Any] = {"key": self.own_key, "doc": self.doc}
        if isinstance(self.written, Field):
            return field(default_factory = self.written.default_factory, **said)
        return field(**said) if self.written is MISSING else field(default = self.written, **said)


@st.composite
def _fields(draw: st.DrawFn, depth: int, keys: str | None, taken: frozenset[str], max_fields: int, leaves: Sequence[Kind] = LEAVES) -> list[_Drawn]:
    """The fields of one class, one at least (unless every name drawn is taken)."""
    names = draw(st.lists(NAMES, min_size = 1, max_size = max(max_fields, 1), unique = True))
    found: list[_Drawn] = []
    used = set(taken)
    for name in names:
        own_key = draw(st.one_of(st.none(), st.none(), st.none(), KEYS))
        key = own_key or _styled(name, keys)
        if key in used or name in taken or name in {entry.name for entry in found}:
            continue
        used.add(key)
        kind = draw(kinds(depth, leaves))
        known, written = _default(draw, kind)
        found.append(_Drawn(name, key, kind, known, written, own_key, draw(DOCS)))
    return found


def _class_of(fields: list[_Drawn], options: dict[str, Any], base: type = Config) -> type:
    annotations = {entry.name: entry.kind.annotation for entry in fields}
    defaults: dict[str, Any] = {}
    for entry in fields:
        written = entry.written_field()
        if written is not MISSING:
            defaults[entry.name] = written
    return make_class(annotations, defaults, base, options)


@st.composite
def schemas(
    draw: st.DrawFn,
    depth: int = 0,
    inherit: bool = True,
    max_fields: int = 5,
    leaves: Sequence[Kind] = LEAVES,
    ) -> Schema:
    """
    A configuration class with one to `max_fields` fields of these scalars (`leaves`), its options drawn; at the top
    (`depth` 0), now and then below a generated base class with fields of its own (its options inherited or said again).
    """
    base: Schema | None = None
    if inherit and depth == 0 and draw(st.integers(0, 3)) == 0:
        base = draw(schemas(depth = depth, inherit = False, max_fields = 3, leaves = leaves))
    options: dict[str, Any] = {}
    if draw(st.integers(0, 3)) == 0:
        options["strict"] = False
    elif base is not None and draw(st.booleans()):
        options["strict"] = True
    frozen = base.frozen if base is not None else draw(st.sampled_from([True, True, False]))
    if not frozen:
        options["frozen"] = False
    if draw(st.integers(0, 2)) == 0:
        options["keys"] = draw(st.sampled_from(["kebab-case", None]))
    strict = options.get("strict", base.strict if base is not None else True)
    keys = options["keys"] if "keys" in options else (base.keys if base is not None else None)
    if base is not None and len({spec.own_key or _styled(spec.name, keys) for spec in base.fields}) < len(base.fields):
        #* `a` and `a_` are one key in kebab-case: a class statement cfgcast refuses (a TypeError), not one to load.
        options.pop("keys", None)
        keys = base.keys
    #* An inherited field's key follows this class's style, unless it names its own.
    inherited = [
        FieldSpec(spec.name, spec.own_key or _styled(spec.name, keys), spec.kind, spec.default, spec.own_key)
        for spec in (base.fields if base is not None else [])
        ]
    taken = frozenset(spec.key for spec in inherited) | frozenset(spec.name for spec in inherited)
    own = draw(_fields(depth, keys, taken, max_fields, leaves))
    cls = _class_of(own, options, base.cls if base is not None else Config)
    specs = inherited + [FieldSpec(entry.name, entry.key, entry.kind, entry.known, entry.own_key) for entry in own]
    return Schema(cls, specs, strict, frozen, keys, base)


# ── data ────────────────────────────────────────────────────────────────────

def data_for(schema: Schema, optional_keys: bool = True) -> st.SearchStrategy[dict[str, Any]]:
    """
    Valid data for a schema, by the keys of a file: every required key, a key with a default now and then (always,
    without `optional_keys`). Values as loading gives them (a section as its dictionary).
    """
    required = {spec.key: spec.kind.values for spec in schema.fields if spec.required or not optional_keys}
    optional = {spec.key: spec.kind.values for spec in schema.fields if not spec.required and optional_keys}
    return st.fixed_dictionaries(required, optional = optional)


@dataclass(frozen = True)
class Fault:
    """A mistake put in data: what it is, the key path it is at, and the problem's type a load must report (None: enforced's own)."""
    what: str
    path: tuple[Any, ...]
    problem: str | None
    warned: bool = False                                # an unknown key a lenient class ignores: in the warning, not the error


def _value_sites(kind: Kind, value: Any, here: tuple[Any, ...]) -> list[Fault]:
    """The mistakes of a value: a wrong one for a scalar (or a `| None` one), and the same in each item of a container."""
    if kind.faultable or (kind.shape == "optional" and kind.inner is not None and kind.inner.faultable):
        return [Fault("wrong", here, None), Fault("section for a value", here, None)]
    if kind.shape in ("list", "tuple", "dict") and kind.inner is not None:
        items = value.items() if isinstance(value, dict) else enumerate(value)
        return [fault for key, item in items for fault in _value_sites(kind.inner, item, (*here, key))]
    return []


def _sites(schema: Schema, data: dict[str, Any], path: tuple[Any, ...], lenient: bool) -> list[Fault]:
    """
    Every mistake that can be made in this data, one per key path (sections followed, the items of lists and
    dictionaries too: a wrong item, a value where an item that is a section belongs).
    """
    strict = schema.strict and not lenient
    found = [Fault("unknown", (*path, f"zz-unknown-{len(path)}"), "unknown", warned = not strict)]
    for spec in schema.fields:
        here = (*path, spec.key)
        if spec.key not in data:
            continue
        value, kind = data[spec.key], spec.kind
        if spec.required:
            found.append(Fault("drop", here, "missing"))
        found += _value_sites(kind, value, here)
        if kind.shape == "section" or (kind.shape == "optional" and kind.inner is not None and kind.inner.shape == "section"):
            found.append(Fault("value for a section", here, "section"))
            below = kind.schema if kind.schema is not None else kind.inner.schema       # type: ignore[union-attr]
            if isinstance(value, dict) and below is not None:
                found += _sites(below, value, here, not strict)
        elif kind.shape == "sections" and kind.schema is not None:
            items = value.items() if isinstance(value, dict) else enumerate(value)
            for key, item in items:
                found.append(Fault("value for a section", (*here, key), "section"))
                found += _sites(kind.schema, item, (*here, key), not strict)
    return found


def _listed(data: Any) -> Any:
    """Data with every tuple a list (what a file gives, and what a mistake can be put in)."""
    if isinstance(data, dict):
        return {key: _listed(value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [_listed(value) for value in data]
    return data


@st.composite
def faulty(draw: st.DrawFn, schema: Schema, max_faults: int = 4) -> tuple[dict[str, Any], list[Fault]]:
    """
    Data for `schema` with one to `max_faults` mistakes, each at its own key path, none inside another's: so each is
    one problem (or one ignored key). The data, and the mistakes made.
    """
    data = _listed(draw(data_for(schema)))
    sites = _sites(schema, data, (), False)
    chosen: list[Fault] = []
    order = draw(st.permutations(sites))
    if draw(st.booleans()):                             # the deepest first, half the time: items of lists, sections in them
        order = sorted(order, key = lambda fault: -len(fault.path))
    for fault in order:
        if len(chosen) >= max_faults:
            break
        if any(fault.path[:len(other.path)] == other.path or other.path[:len(fault.path)] == fault.path for other in chosen):
            continue
        chosen.append(fault)
    if not chosen:
        chosen = [sites[0]]
    for fault in chosen:
        at: Any = data
        for part in fault.path[:-1]:
            at = at[part]
        last = fault.path[-1]
        if fault.what == "drop":
            del at[last]
        elif fault.what == "unknown":
            at[last] = draw(st.sampled_from([1, "x", {"a": 1}, [1, 2], None]))
        elif fault.what == "wrong":
            at[last] = WRONG_TEXT
        elif fault.what == "section for a value":
            at[last] = {"nested": 1}
        else:
            at[last] = 7
    return data, chosen


def copy_data(data: Any) -> Any:
    """A deep copy of data (dictionaries and lists), the values themselves shared: a mutation leaves the original as it was."""
    if isinstance(data, dict):
        return {key: copy_data(value) for key, value in data.items()}
    if isinstance(data, list):
        return [copy_data(value) for value in data]
    return data
