"""
From a dictionary to a schema instance. enforced checks and coerces each value; this module
does what it doesn't: sections made from sub-dictionaries, unknown and missing keys, and every
problem gathered with its key path before anything is raised.

One pass per level: the keys are sorted into known and unknown, each section is built first
(its problems collected, its place left empty if it failed), and the class is then constructed
once with what is left. enforced reports every wrong value of that construction at once
(`InvalidDataError.errors()`); a key that is missing, here or below, is reported by this module
and enforced's report of it is dropped, so nothing is said twice.

`strict = False` holds for everything below the class it is written on: a newer file can add a key at
any level. What that ignores is gathered too, and said in one `ConfigWarning`.
"""
from dataclasses import MISSING, dataclass, field as _field, is_dataclass
from types import NoneType
from typing import Any, Sequence, get_type_hints
from enforced import InvalidDataError, validate_function
from enforced.data_types import SecretStr
import difflib
import os
import warnings
from ._errors import MASK, ConfigError, ConfigWarning, Problem
from ._hints import OPTIONS_ATTR, SectionKind, members as _members, mentions_secret as _mentions_secret, keys_of as _keys_of, options_of as _options, section_of as _section_of
from ._sources import Path, Sources, note_loaded

#* What a `post_init` problem says in place of an exception's text that holds a secret.
SECRET_IN_TEXT = "(its text is left out: it holds a secret)"

#* How near an unknown key must be to a key of its level to be suggested: difflib's ratio, case ignored.
#* One letter changed or two swapped in a key of four (`prot`, `port`) is 0.75.
NEAR = 0.75

_OUR_FILES = (os.path.dirname(os.path.abspath(__file__)) + os.sep,)


def build[T](schema: type[T], data: dict[str, Any], file: str | Sources, found: Sequence[Problem] = ()) -> T:
    """
    `schema` from `data`; a `ConfigError` with all of `problems_of` if there are any. Unknown keys that
    were ignored are warned about first, also when an error follows: `prot` ignored explains `port` missing.
    `file` is the one file the data came from, or the `Sources` of a load from several. `found`: problems
    the load met before the build (a file without its section), said first, with the rest.
    """
    sources = file if isinstance(file, Sources) else Sources((str(file),))
    run = _Run(sources)
    built, problems = _build(schema, data, (), False, run)
    problems = [*found, *problems]
    if run.ignored:
        #* skip_file_prefixes: the warning points at the caller's line, whichever way in was taken.
        warnings.warn(ConfigWarning(sources.names, schema, run.ignored), skip_file_prefixes = _OUR_FILES)
    if problems:
        #* The first exception of a __post_init__ is the cause: its traceback is there for a debugger.
        raise ConfigError(sources.names, schema, problems) from (run.raised[0] if run.raised else None)
    return built


def problems_of(schema: type, data: dict[str, Any], loc: tuple[str | int, ...]) -> list[Problem]:
    """
    Everything wrong at this level and below: unknown keys (when strict here and above), missing keys (no
    default), a section that isn't a dictionary, and the enforced errors of the values
    (`InvalidDataError.errors()`, their `loc` put after this one). `loc` is the file, then the key path so far.
    """
    return _build(schema, data, tuple(loc[1:]), False, _Run(Sources((str(loc[0]),))))[1]


@dataclass
class _Run:
    """What one `build` gathers besides the problems: the keys a lenient schema ignored, the exceptions of `__post_init__`s."""
    sources: Sources
    ignored: list[Problem] = _field(default_factory = list)
    raised: list[Exception] = _field(default_factory = list)


# ── one level ───────────────────────────────────────────────────────────────

def _build(schema: type, data: Any, path: Path, lenient: bool, run: _Run) -> tuple[Any, list[Problem]]:
    """
    `(instance, [])`, or `(None, problems)`. `path` is the key path of this level (a problem's `loc` is its
    source, then its path); `lenient`: a class above said `strict = False`; `run.ignored` is added to.
    """
    sources, ignored = run.sources, run.ignored
    if not isinstance(data, dict):
        return None, [_not_sections("one", schema, data, path, sources)]
    strict = _options(schema).strict and not lenient
    hints = _hints(schema)
    keys = _keys_of(schema)                                         # the key of a file -> its field
    names = {field.name: key for key, field in keys.items()}
    problems: list[Problem] = []
    arguments: dict[str, Any] = {}
    secret = set()

    for key, value in data.items():
        here = (*path, key)
        if key not in keys:
            #* No "input": whether the value of a key nobody declared is a secret, nothing can say.
            #* A suggestion names a key of the schema, never a value: it is safe in a message and a warning.
            said, ctx = "key not in the schema", {"schema": schema.__name__}
            suggestion = _suggestion(key, keys, names, data)
            if suggestion is not None:
                ctx["suggestion"] = suggestion
                if names.get(key, key) != key:                      # the field's name, where the file has another key for it
                    said += f" (the key of this field is {suggestion!r})"
                else:
                    said += f" (did you mean {suggestion!r}?)"
            (problems if strict else ignored).append(sources.problem("unknown", here, said, ctx))
            continue
        name = keys[key].name
        hint = hints.get(name)
        if _mentions_secret(hint):
            secret.add(name)
        found = _section_of(hint)
        if found is not None and found[0] == "one" and value is None and not _optional(hint):
            #* A section with nothing below it (YAML `db:` with every key commented out) is empty, not null:
            #* its own missing keys are said, or its defaults taken.
            value = {}
        if found is not None and not (value is None and _optional(hint)):
            built, below = _sections(found[0], found[1], value, here, not strict, run)
            if below:
                problems += below
                continue                                            # left out: enforced would call it missing
            value = built
        arguments[name] = value

    for key, field in keys.items():
        if key in data:
            continue
        if field.default is MISSING and field.default_factory is MISSING:
            #* The last file: a key that no layer has is missing from the one that had the last word (in an item of
            #* `section_files`, that item's file).
            problems.append(sources.problem("missing", (*path, key), "missing key", {"schema": schema.__name__}, sources.missing_in(path)))
        else:
            sources.defaults.add((*path, key))

    try:
        instance = _construct(schema, arguments)
    except InvalidDataError as error:
        for entry in error.errors():
            if entry["type"] == "missing":                          # said above, or a section that failed below
                continue
            if entry["loc"] and entry["loc"][0] in secret and "input" in entry:
                entry["input"] = MASK
            #* enforced says the field's name: the file's key in its place.
            inner = [names.get(entry["loc"][0], entry["loc"][0]), *entry["loc"][1:]] if entry["loc"] else []
            problems.append(sources.placed(entry, (*path, *inner)))
        return None, problems
    except Exception as error:                                      # a __post_init__ that raised: not BaseException (Ctrl-C goes through)
        #* No "input": the exception is about the whole section, which may hold its secrets. The text is the
        #* user's own: where it holds the text of a secret this level knows, all of it is left out. Not the
        #* secret alone: what is around a mask tells it (`re**********lica` is the secret `p`). Nor is that
        #* exception the cause: a traceback would print its text.
        message = str(error)
        if any(known in message for known in _secret_texts(arguments, secret)):
            message = SECRET_IN_TEXT
        else:
            run.raised.append(error)
        text = f"{type(error).__name__}: {message}" if message else type(error).__name__
        problems.append(sources.problem("post_init", path, text, {"schema": schema.__name__, "exception": type(error).__name__}))
        return None, problems
    if problems:
        return None, problems
    #* For sources_of: where this instance was built from. Kept beside it, not on it (`_sources._LOADED`).
    note_loaded(instance, sources, path)
    return instance, []


def _suggestion(key: Any, keys: dict[str, Any], names: dict[str, str], given: dict[Any, Any]) -> str | None:
    """
    The key to write in place of an unknown one: the key of the field it names (a field's Python name, where the
    file has another key for it: `max_size` is `max-size`), else the one key of this level, not given already,
    that it is nearest to by spelling (`prot` is `port`; a key or its field's name, case ignored). None if none is near.
    """
    if names.get(key, key) != key:
        return names[key]
    if not isinstance(key, str):
        return None
    candidates: dict[str, str] = {}                                 # a spelling, lower case -> the key it stands for
    for known, field in keys.items():
        if known not in given:
            for spelling in (known, field.name):
                candidates.setdefault(spelling.lower(), known)
    near = difflib.get_close_matches(key.lower(), candidates, n = 1, cutoff = NEAR)
    return candidates[near[0]] if near else None


def _construct(schema: type, arguments: dict[str, Any]) -> Any:
    """
    The instance, every value checked and converted. A configuration checks itself (`enforced.dataclass`); a
    plain dataclass used as a section doesn't, so its `__init__` is called through enforced, with the same
    `coerce` and `deep`: what a section holds is checked whichever kind of class it is.
    """
    if OPTIONS_ATTR in vars(schema):
        return schema(**arguments)
    made: Any = schema                                              # a dataclass: its __new__ is object's, its __init__ the fields'
    instance = made.__new__(made)
    validate_function(made.__init__, (instance,), arguments, coerce = True, deep = True)
    return instance


def _secret_texts(arguments: dict[str, Any], secret: set[str]) -> set[str]:
    """The real text of every secret among the arguments of a class: its own `SecretStr` fields, and those of the sections built below."""
    found: set[str] = set()

    def walk(value: Any, is_secret: bool) -> None:
        if isinstance(value, SecretStr):
            found.add(value.get_secret_value())
        elif isinstance(value, str):
            if is_secret:
                found.add(value)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item, is_secret)
        elif isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                walk(item, is_secret)
        elif is_dataclass(value) and not isinstance(value, type):
            for name in getattr(value, "__dataclass_fields__", {}):
                walk(getattr(value, name, None), False)

    for key, value in arguments.items():
        walk(value, key in secret)
    return {text for text in found if text}                         # an empty text would be "replaced" everywhere


def _sections(
    kind: SectionKind,
    section: type,
    value: Any,
    path: Path,
    lenient: bool,
    run: _Run) -> tuple[Any, list[Problem]]:
    """The value of a field of sections, built: one, or each item of a list / dictionary of them (its index or key in the path)."""
    if kind == "one":
        return _build(section, value, path, lenient, run)
    pairs: list[tuple[Any, Any]]
    if kind == "dict" and isinstance(value, dict):
        pairs = list(value.items())
    elif kind != "dict" and isinstance(value, (list, tuple)):
        pairs = list(enumerate(value))
    else:
        return None, [_not_sections(kind, section, value, path, run.sources)]
    problems: list[Problem] = []
    items = []
    for key, item in pairs:
        built, below = _build(section, item, (*path, key), lenient, run)
        problems += below
        items.append((key, built))
    if problems:
        return None, problems
    if kind == "dict":
        return dict(items), []
    return (tuple if kind == "tuple" else list)(built for _, built in items), []


_EXPECTED = {"one": "a section of keys", "list": "a list of sections", "tuple": "a list of sections", "dict": "sections by name"}


def _not_sections(kind: SectionKind, section: type, value: Any, path: Path, sources: Sources) -> Problem:
    """
    The problem of a value that isn't what a field of sections takes. No "input": what stands in a
    section's place may hold the secrets of that section.
    """
    name = getattr(section, "__name__", str(section))
    expected = {"one": name, "list": f"list[{name}]", "tuple": f"tuple[{name}, ...]", "dict": f"dict[str, {name}]"}[kind]
    return sources.problem("section", path, f"expected {_EXPECTED[kind]}, got {type(value).__name__}", {"expected": expected})


# ── what a schema says ──────────────────────────────────────────────────────

def _hints(schema: type) -> dict[str, Any]:
    return get_type_hints(schema, include_extras = True)


def _optional(hint: Any) -> bool:
    return NoneType in _members(hint)
