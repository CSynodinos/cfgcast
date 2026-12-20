"""
One reader per format: a file in, a plain dictionary out. Readers don't know the schema, except
`read_ini`, which needs it to know which values are lists.

A file that isn't valid in its format raises what its parser raises (`json.JSONDecodeError`,
`tomllib.TOMLDecodeError`, `yaml.YAMLError`), the text of the file it holds (`doc`) blanked: only its
line breaks are kept, so the line and column stay right and a pickled error holds no value. An ini
file is a `ValueError` that names the file and the line (`app.ini:3: ...`), never the line's text:
configparser's own error echoes it, and a line without its `=` may be a secret. A file whose top
level isn't a mapping, an ini file whose sections clash, and a file nested too deeply for the parser
(`app.toml: nested too deeply to be read`, where it would be a `RecursionError`) are `ValueError`s.
"""
from typing import Any, Literal, get_args, get_type_hints
from ._hints import is_dict, is_list, keys_of, members, section_of, split_list
import collections.abc
import configparser
import io
import json
import os
import re
import tomllib


type RawConfigData = dict[str, Any]
type CfgType = Literal["json", "toml", "ini", "yaml"]


def read_json(file: str | os.PathLike[str]) -> RawConfigData:
    """`json.loads`; a top level that isn't an object is an error."""
    return parse_json(text_of(file, "json"), file)


def read_toml(file: str | os.PathLike[str]) -> RawConfigData:
    """`tomllib.loads` of the file's bytes as UTF-8 (what `tomllib.load` does)."""
    return parse_toml(text_of(file, "toml"), file)


def read_ini(file: str | os.PathLike[str], schema: type | None = None) -> RawConfigData:
    """
    `configparser`: each section a nested dictionary, keys as written (`optionxform = str`).
    `[DEFAULT]` holds the top-level keys, and is not copied into the other sections. A dotted
    section is nesting (`[db.replica]`: `replica` inside `db`). A value is split on commas
    into a list where the schema's field is a `list[...]` (`hosts = a, b, c`; `hosts =` is an
    empty list). Interpolation is off: a `%` is a `%`. A field that is a list of sections
    (`servers: list[Server]`) can't be given in ini: a `ValueError` that names it.
    """
    return parse_ini(text_of(file, "ini"), file, schema)


def read_yaml(file: str | os.PathLike[str]) -> RawConfigData:
    """
    `yaml.safe_load` with YAML 1.2 booleans: a `SafeLoader` whose bool resolver matches only
    `true` / `false`, so `country: no` stays `"no"` (a `bool` field still takes `yes`
    through enforced's coercion). PyYAML is imported here, and by the YAML writer: a `ModuleNotFoundError`
    that says `pip install cfgcast[yaml]` when it is missing. An empty file is an empty mapping.
    """
    return parse_yaml(text_of(file, "yaml"), file)


CONFIG_READERS: dict[str, collections.abc.Callable[..., RawConfigData]] = {"json": read_json, "toml": read_toml, "ini": read_ini, "yaml": read_yaml}


# ── a file's text, and the text parsed ──────────────────────────────────────
# A load reads each file once: the text is parsed here, and its lines are found in the same text (`_locate`).

def text_of(file: str | os.PathLike[str], cfg_type: str) -> str:
    """The text of a file, UTF-8. TOML's as its bytes decoded (tomllib's rule: a lone carriage return stays what it is)."""
    if cfg_type == "toml":
        with open(file, "rb") as stream:
            return stream.read().decode("utf-8")
    with open(file, encoding = "utf-8") as stream:
        return stream.read()


def parse_json(text: str, file: str | os.PathLike[str]) -> RawConfigData:
    try:
        return _mapping(json.loads(text), file)
    except json.JSONDecodeError as error:
        _blank_doc(error)
        raise
    except RecursionError:                                          # the C parser's "Stack overflow"
        raise _too_deep(file) from None


def parse_toml(text: str, file: str | os.PathLike[str]) -> RawConfigData:
    try:
        return tomllib.loads(text)                                  # a TOML document is always a table
    except tomllib.TOMLDecodeError as error:
        _blank_doc(error)
        raise
    except RecursionError:
        raise _too_deep(file) from None


def parse_ini(text: str, file: str | os.PathLike[str], schema: type | None = None) -> RawConfigData:
    #* default_section names a section nobody writes, so [DEFAULT] is an ordinary one: its keys
    #* are not copied into the others (they are the top-level keys).
    parser = configparser.ConfigParser(interpolation = None, default_section = "\0no default\0", strict = True)
    parser.optionxform = str                                        # type: ignore[assignment,method-assign]  # keys as written
    refused: str | None = None
    try:
        parser.read_string(text, source = os.fspath(file))
    except configparser.Error as error:
        refused = _ini_refusal(error, file)
    if refused is not None:
        #* Raised out of the except: configparser's error (the line's text) is not even its __context__.
        raise ValueError(refused)
    data: RawConfigData = {}
    for section in parser.sections():
        values = dict(parser.items(section, raw = True))
        if section == "DEFAULT":
            _merge(data, values, (), file)
            continue
        if any(not part for part in section.split(".")):
            raise ValueError(f"{os.fspath(file)}: section [{section}] has an empty part in its name")
        target = data
        for depth, part in enumerate(parts := section.split(".")):
            existing = target.setdefault(part, {})
            if not isinstance(existing, dict):
                raise ValueError(
                    f"{os.fspath(file)}: [{section}] clashes with the key "      # never its value: it may be a secret
                    f"{'.'.join(parts[:depth + 1])}"
                    )
            target = existing
        _merge(target, values, tuple(parts), file)
    if schema is not None:
        split_lists(data, schema, file)
    return data


def parse_yaml(text: str, file: str | os.PathLike[str]) -> RawConfigData:
    yaml, loader = yaml_loader()
    #* A stream, not the text: PyYAML's error then has no snippet of the line (which may be a value), only its place.
    stream = io.StringIO(text)
    stream.name = os.fspath(file)                                   # type: ignore[misc]  # what PyYAML names in an error
    try:
        data = yaml.load(stream, Loader = loader)
    except RecursionError:
        raise _too_deep(file) from None
    return _mapping(data, file, empty_is_none = True)


PARSERS: dict[str, collections.abc.Callable[..., RawConfigData]] = {"json": parse_json, "toml": parse_toml, "ini": parse_ini, "yaml": parse_yaml}


# ── helpers ─────────────────────────────────────────────────────────────────

def _too_deep(file: str | os.PathLike[str]) -> ValueError:
    """A file nested deeper than its parser can go (it raised a `RecursionError`)."""
    return ValueError(f"{os.fspath(file)}: nested too deeply to be read")


def _blank_doc(error: Exception) -> None:
    """
    The text of the file a parser's error holds (`doc`: JSON's, and TOML's from 3.14) with every character but a
    line break made a space: its line and column stay right (also those of an unpickled `JSONDecodeError`, worked
    out from `doc` again), and the error, pickled or looked into, holds no value.
    """
    doc = getattr(error, "doc", None)
    if isinstance(doc, str):
        error.doc = re.sub(r"[^\r\n]", " ", doc)                      # type: ignore[attr-defined]


def _ini_refusal(error: configparser.Error, file: str | os.PathLike[str]) -> str:
    """
    What configparser refused, said with the file, the line, and a section or key name where there is one:
    never the text of a line (configparser's own message echoes it, and a line without its `=` may be a secret).
    """
    name = os.fspath(file)

    def at(line: Any) -> str:
        return f"{name}:{line}" if isinstance(line, int) else name

    if isinstance(error, configparser.MissingSectionHeaderError):
        return f"{at(error.lineno)}: a line before the first [section] header (the top-level keys go under [DEFAULT])"
    if isinstance(error, configparser.ParsingError):
        #* MultilineContinuationError (3.13+) is a ParsingError with a lineno and no list of errors.
        lines = [line for line, _ in getattr(error, "errors", ())] or [getattr(error, "lineno", None)]
        also = f" (also line{'s' if len(lines) > 2 else ''} {', '.join(str(line) for line in lines[1:])})" if len(lines) > 1 else ""
        return f"{at(lines[0])}: not a key = value line, a [section] header or a comment{also}"
    if isinstance(error, configparser.DuplicateOptionError):
        return f"{at(error.lineno)}: the key {error.option} is written twice in [{error.section}]"
    if isinstance(error, configparser.DuplicateSectionError):
        return f"{at(error.lineno)}: the section [{error.section}] is written twice"
    return f"{name}: not a valid ini file ({type(error).__name__})"

def _mapping(data: Any, file: str | os.PathLike[str], empty_is_none: bool = False) -> RawConfigData:
    if data is None and empty_is_none:                              # an empty YAML file (a JSON null is no mapping)
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{os.fspath(file)}: the top level must be a mapping of keys, got {type(data).__name__}")
    return data


def _merge(target: RawConfigData, values: dict[str, str], where: tuple[str, ...], file: str | os.PathLike[str]) -> None:
    """The keys of one ini section into its dictionary; a key that is also a section is a clash."""
    for key, value in values.items():
        if isinstance(target.get(key), dict):
            raise ValueError(f"{os.fspath(file)}: the key {'.'.join((*where, key))} clashes with a section of that name")
        target[key] = value


def _hints(schema: type) -> dict[str, Any]:
    try:
        return get_type_hints(schema, include_extras = True)
    except Exception:                                               # unresolvable: nothing is split; build reports it
        return {}


def split_lists(data: RawConfigData, schema: type, file: str | os.PathLike[str], path: tuple[str, ...] = ()) -> None:
    """
    In place: the text of each field the schema types as a list, split on commas, in every section (also
    the sections of a `dict[str, Section]`, which ini writes as `[field.name]`). A `ValueError` for a
    list of sections given as text: ini can't hold one.
    """
    hints = _hints(schema)
    for name, field in keys_of(schema).items():                     # by the key of the file, which is what data has
        if name not in data:
            continue
        hint = hints.get(field.name)
        value, found = data[name], section_of(hint)
        if found is None:
            data[name] = _split_in(value, hint)
            continue
        kind, section = found
        if kind == "one" and isinstance(value, dict):
            split_lists(value, section, file, (*path, name))
        elif kind == "dict" and isinstance(value, dict):
            for key, item in value.items():
                if isinstance(item, dict):
                    split_lists(item, section, file, (*path, name, key))
        elif kind in ("list", "tuple") and isinstance(value, str):
            raise ValueError(
                f"{os.fspath(file)}: {'.'.join((*path, name))} is a list of sections ({section.__name__}), "
                f"which ini can't hold: use JSON, TOML or YAML for this configuration"
                )


def _split_in(value: Any, hint: Any) -> Any:
    """A value of ini as its field wants it: text for a list split, and so for each value of a dictionary (`dict[str, list[str]]`)."""
    if isinstance(value, str) and is_list(hint):
        return split_list(value)
    if isinstance(value, dict) and is_dict(hint):
        inner = [args[1] for member in members(hint) if len(args := get_args(member)) == 2]
        if inner:
            return {key: _split_in(item, inner[0]) for key, item in value.items()}
    return value


_YAML: tuple[Any, Any] | None = None


def yaml_loader() -> tuple[Any, Any]:
    """PyYAML and a `SafeLoader` class with the YAML 1.2 booleans, made once (imported on first use)."""
    global _YAML
    if _YAML is None:
        try:
            import yaml
        except ModuleNotFoundError as missing:
            raise ModuleNotFoundError(
                "reading YAML needs PyYAML: pip install cfgcast[yaml] (or pip install PyYAML)", name = "yaml"
                ) from missing

        class Loader(yaml.SafeLoader):
            pass

        bool_tag = "tag:yaml.org,2002:bool"
        #* Each loader class has its own table (PyYAML copies it on the first add): the bool resolver
        #* is taken out of the copy and put back with the two YAML 1.2 spellings only.
        Loader.yaml_implicit_resolvers = {
            first: [(tag, regexp) for tag, regexp in resolvers if tag != bool_tag]
            for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
            }
        Loader.add_implicit_resolver(bool_tag, re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF"))
        _YAML = (yaml, Loader)
    return _YAML
