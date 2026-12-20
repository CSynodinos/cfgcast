"""
`Config.load`: read a file (or several, in layers: the files of a list of sections, a secrets directory,
`.env` files and the environment over them) and build the schema from it.
"""
from ._errors import Problem
from ._readers import PARSERS, CfgType, RawConfigData, split_lists, text_of
from ._base import SUFFIXES, File, _format_of, is_config
from ._build import build
from ._hints import SectionKind, hints_of, keys_of, options_of, section_of
from ._locate import locate
from ._sources import (
    NO_FILE,
    OVERRIDES,
    OptionalFile,
    Path,
    Sources,
    field_of,
    files_of,
    is_absent,
    layer,
    read_env,
    read_env_file,
    read_secrets_dir,
    text_value,
    )
from collections.abc import Mapping, Sequence
from typing import Any, Literal
import glob
import os

__all__ = ["SUFFIXES", "load", "parse_overrides"]

def load(
    schema: type,
    file: File | Sequence[File],
    cfg_type: str,
    *,
    env_prefix: str | None = None,
    env: Mapping[str, str] | None = None,
    env_file: File | Sequence[File] | None = None,
    secrets_dir: File | None = None,
    section: str | Sequence[str] | None = None,
    section_files: Mapping[str, str | os.PathLike[str] | Sequence[File]] | None = None,
    overrides: Mapping[str, Any] | None = None) -> Any:
    """
    What `Config.load` does (its docstring says how). The layers, each over the one before:
    the files < `section_files` < `secrets_dir` < `env_file`s < the environment < `overrides`.
    """
    options = options_of(schema)
    if env_prefix is not None and not isinstance(env_prefix, str):
        raise TypeError(f"env_prefix must be text (or None for no environment variables), got {env_prefix!r}")
    prefix = env_prefix if env_prefix is not None else options.env_prefix
    for name, given in (("env", env), ("env_file", env_file)):
        if given is not None and prefix is None:
            raise TypeError(f"{name} is read only with an env_prefix (env_prefix = \"\" takes every variable that names a field)")
    env_files = files_of(env_file if env_file is not None else options.env_file, "env_file") \
        if env_file is not None or options.env_file is not None else []
    secrets = secrets_dir if secrets_dir is not None else options.secrets_dir
    if secrets is not None and not isinstance(secrets, (str, os.PathLike, OptionalFile)):
        raise TypeError(f"secrets_dir must be a path (or optional(path)), got {secrets!r}")
    within = _section_path(section)
    #* Each field read one file per item: its key path, how it holds sections and their class, the name of the
    #* whole (the glob as written), and the files with their formats (known before any file is read).
    parts = _section_files(schema, section_files)
    if overrides is not None and not isinstance(overrides, Mapping):
        raise TypeError(f"overrides must be a dictionary of keys, got {type(overrides).__name__}")
    one = isinstance(file, (str, os.PathLike, OptionalFile))
    if not one and not isinstance(file, (list, tuple)):
        raise TypeError(f"file must be a path or a list of paths, got {file!r}")
    files: list[File] = [file] if one else list(file)               # type: ignore[list-item, arg-type]
    for layer_file in files:
        if not isinstance(layer_file, (str, os.PathLike, OptionalFile)):
            raise TypeError(f"file must be a path or a list of paths, got {layer_file!r} in the list")
    if not files and prefix is None and overrides is None and secrets is None and not parts:
        raise ValueError("no file to load: the list of files is empty")
    #* Every format is known before any file is read: a wrong suffix in the last layer is said first,
    #* also that of an optional file that isn't there (a mistake in the program, not a missing file).
    formats = [_format_of(_path(layer_file), cfg_type) for layer_file in files]

    #* Each layer: the source's name, the key path it gives (a variable; () for a file), its data, its line,
    #* and the key paths of what it holds that other sources gave (the items of section_files, each its file's).
    layers: list[tuple[str, Path, RawConfigData, int | None, tuple[tuple[Path, str], ...]]] = []
    names: list[str] = []
    last: str | None = None
    absent: list[Problem] = []                                      # a file that has no such section
    lines: dict[str, dict[Path, int]] = {}
    for layer_file, selected_cfg_type in zip(files, formats):
        path = _path(layer_file)
        try:
            text = text_of(path, selected_cfg_type)
        except FileNotFoundError:
            if isinstance(layer_file, OptionalFile) and is_absent(path):
                continue
            raise
        last = os.fspath(path)
        names.append(last)
        data = PARSERS[selected_cfg_type](text, path)
        lines[last] = locate(selected_cfg_type, text, data)         # of the whole file: a section is found by its whole path
        for depth, key in enumerate(within):
            #* No "input": what stands in a section's place may hold its secrets.
            if key not in data:
                absent.append({"type": "missing", "loc": [last, *within[:depth + 1]], "msg": "missing section",
                               "ctx": {"schema": schema.__name__}})
                break
            if not isinstance(data[key], dict):
                absent.append({"type": "section", "loc": [last, *within[:depth + 1]],
                               "msg": f"expected a section of keys, got {type(data[key]).__name__}",
                               "ctx": {"expected": schema.__name__}})
                break
            data = data[key]
        else:
            if selected_cfg_type == "ini":                          # lists are split where the schema starts
                split_lists(data, schema, path, tuple(within))
            layers.append((last, (), data, None, ()))
    file_names = frozenset(names)
    item_names: set[str] = set()
    part_names: set[str] = set()                                    # the item files and the globs of section_files
    item_layers: list[RawConfigData] = []
    for key_path, kind, item_schema, whole, item_files in parts:
        items: list[tuple[Any, str, RawConfigData]] = []           # (index or key, file, data)
        for item_file, selected_cfg_type in item_files:
            path = _path(item_file)
            try:
                text = text_of(path, selected_cfg_type)
            except FileNotFoundError:
                if isinstance(item_file, OptionalFile) and is_absent(path):
                    continue
                raise
            name = os.fspath(path)
            data = PARSERS[selected_cfg_type](text, path)
            if selected_cfg_type == "ini":
                split_lists(data, item_schema, path)
            item_key: Any = os.path.splitext(os.path.basename(name))[0] if kind == "dict" else len(items)
            for other_key, other, _ in items:
                if other_key == item_key:
                    raise ValueError(f"section_files: {other} and {name} are both the item {item_key!r} of {'.'.join(key_path)}")
            items.append((item_key, name, data))
            #* The file's own lines, under the item's path: a problem names the item's file and its line in it.
            lines[name] = {(*key_path, item_key, *inner): line for inner, line in locate(selected_cfg_type, text, data).items()}
        value: Any = {key: data for key, _, data in items} if kind == "dict" else [data for _, _, data in items]
        for key in reversed(key_path):
            value = {key: value}
        names += [name for _, name, _ in items] or [whole]
        item_names.update(name for _, name, _ in items)
        part_names.update([*(name for _, name, _ in items), whole])
        item_layers.append(value)
        layers.append((whole, key_path, value, None, tuple(((*key_path, key), name) for key, name, _ in items)))
    if secrets is not None:
        try:
            found = read_secrets_dir(schema, _path(secrets))
        except FileNotFoundError:
            if not (isinstance(secrets, OptionalFile) and is_absent(_path(secrets))):
                raise
        else:
            names += [name for name, _, _ in found]
            layers += [(name, path_, data, None, ()) for name, path_, data in found]
    if prefix is not None:
        for one_env_file in env_files:
            try:
                in_file = read_env_file(_path(one_env_file))
            except FileNotFoundError:
                if not (isinstance(one_env_file, OptionalFile) and is_absent(_path(one_env_file))):
                    raise
                continue
            name = os.fspath(_path(one_env_file))
            names.append(name)
            for variable, path_, data in read_env(schema, prefix, {key: text for key, (text, _) in in_file.items()}):
                layers.append((name, path_, data, in_file[variable][1], ()))
        variables = read_env(schema, prefix, os.environ if env is None else env)
        if variables or not names:
            names.append(f"{prefix}*")                              # the environment, in the head of an error
        layers += [(variable, path_, data, None, ()) for variable, path_, data in variables]
    if overrides:
        names.append(OVERRIDES)
        layers.append((OVERRIDES, (), _copied(overrides), None, ()))    # a copy: a layer is merged into, the caller's is not

    sources = Sources(tuple(names), within, file_names)
    sources.lines.update(lines)
    sources.items = frozenset(item_names)
    if last is not None:
        sources.last = last                                         # a missing key names the last file
    else:                                                           #* never a section_files item: it holds one item, not the whole
        sources.last = next((name for name in reversed(names) if name not in part_names), NO_FILE)
    merged: RawConfigData = {}
    replacing = {id(value) for value in item_layers}
    for name, path_, data, line, notes in layers:
        if id(data) in replacing:                                   #* section_files: the items replace the files' value, a dictionary too
            at: Any = merged
            for key in path_[:-1]:
                at = at.get(key) if isinstance(at, dict) else None
            if isinstance(at, dict):
                at.pop(path_[-1], None)
        layer(merged, data, name, sources)
        for noted, by in notes:                                     # after the whole: an item is its file's
            sources.note(noted, by)
        if line is not None:
            sources.lines.setdefault(name, {})[path_] = line
    #* A file without the section is one problem among the others: the build goes on with the files that have it.
    return build(schema, merged, sources, absent)


def parse_overrides(arguments: Sequence[str], schema: type) -> dict[str, Any]:
    """
    The `overrides` of `Config.load` from texts as a command line has them: `["db.port=9090", "debug=true"]` is
    `{"db": {"port": "9090"}, "debug": "true"}`. A dot between levels, the value everything after the first
    `=`. Values stay text (the load converts them), except where the schema's field is a list (`hosts=a,b`
    or a JSON array) or a dictionary (a JSON object), as for an environment variable. A key is matched to
    the schema as written, else without regard to case and with `_` for `-`; one the schema doesn't have
    is kept as written, for the load to report with everything else.

        >>> overrides = parse_overrides(sys.argv[1:], App)
        >>> app = App.load("app.toml", overrides = overrides)

    A `ValueError` for an argument that is no `KEY=VALUE`, and for two that can't both hold (`db=x` and
    `db.port=1`): it names the argument's position or its key, never its value. The same key twice: the later one.
    """
    if not (isinstance(schema, type) and is_config(schema)):
        raise TypeError(f"parse_overrides: {schema!r} is no configuration (a class below Config)")
    if isinstance(arguments, str) or not isinstance(arguments, Sequence):
        raise TypeError(f"parse_overrides takes a list of KEY=VALUE texts, got {type(arguments).__name__}")
    found: dict[str, Any] = {}
    leaves: set[tuple[str, ...]] = set()
    for position, argument in enumerate(arguments, 1):
        if not isinstance(argument, str):
            raise TypeError(f"parse_overrides: argument {position} is no text")
        key, equals, text = argument.partition("=")
        parts = [part.strip() for part in key.split(".")]
        if not equals or not all(parts):
            raise ValueError(f"override {position} is not KEY=VALUE (db.port=9090)")
        target = field_of(schema, parts)
        path, value = (target[0], text_value(".".join(target[0]), text, target[1])) if target else (parts, text)
        at = found
        for depth, part in enumerate(path[:-1]):
            if tuple(path[:depth + 1]) in leaves:
                raise ValueError(f"overrides give both {'.'.join(path[:depth + 1])} and {'.'.join(path)}: one is inside the other")
            at = at.setdefault(part, {})
        if tuple(path) not in leaves and isinstance(at.get(path[-1]), dict):
            raise ValueError(f"overrides give both {'.'.join(path)} and a key inside it")
        at[path[-1]] = value
        leaves.add(tuple(path))
    return found


def _copied(data: Mapping[str, Any]) -> dict[str, Any]:
    return {key: _copied(value) if isinstance(value, Mapping) else value for key, value in data.items()}


#* A field read one file per item: (key path, kind, the section, the name of the whole, [(file, format)]).
type _Part = tuple[Path, SectionKind, type, str, list[tuple[File, CfgType]]]


def _section_files(schema: type, section_files: Mapping[str, Any] | None) -> list[_Part]:
    """
    What `section_files` says, checked: each key a key path to a list, tuple or dictionary of sections of
    `schema`, each value a glob (its matches sorted by name; a path without a wildcard is that one file) or a
    list of files. A `TypeError` names the key path; the format of every file is known before any is read,
    each by its own suffix (`cfg_type` is the main files').
    """
    if section_files is None:
        return []
    if not isinstance(section_files, Mapping):
        raise TypeError(f"section_files must be a dictionary of key paths to files, got {type(section_files).__name__}")
    parts: list[_Part] = []
    for key, given in section_files.items():
        target = _sections_field(schema, key) if isinstance(key, str) else None
        if target is None:
            raise TypeError(
                f"section_files: {key!r} is no list, tuple or dictionary of sections of {schema.__name__} "
                f"(a key path as the file has it: \"servers\", \"cluster.servers\")"
                )
        key_path, kind, item_schema = target
        files: list[File]
        if isinstance(given, (str, os.PathLike)):
            whole = os.fspath(given)
            files = list(sorted(glob.glob(whole))) if glob.has_magic(whole) else [whole]
        elif isinstance(given, OptionalFile):
            raise TypeError(f"section_files[{key!r}]: a glob or a list of files (a glob that matches nothing is already an empty list)")
        else:
            files = files_of(given, f"section_files[{key!r}]")
            whole = f"[{', '.join(os.fspath(_path(file)) for file in files)}]"
        parts.append((key_path, kind, item_schema, whole, [(file, _format_of(_path(file), "infer")) for file in files]))
    return parts


def _sections_field(schema: type, key: str) -> tuple[Path, SectionKind, type] | None:
    """The key path, kind and section of the field a dotted key path names, where it is a list, tuple or dictionary of sections."""
    parts = key.split(".")
    for depth, part in enumerate(parts):
        field = keys_of(schema).get(part)
        found = section_of(hints_of(schema).get(field.name)) if field is not None else None
        if found is None:
            return None
        if depth == len(parts) - 1:
            return (tuple(parts), *found) if found[0] != "one" else None
        if found[0] != "one":                                       # only a section has fields to go on with
            return None
        schema = found[1]
    return None


def _section_path(section: str | Sequence[str] | None) -> tuple[str, ...]:
    """The keys of `section`: `"tool.myapp"` or `["tool", "myapp"]`; `()` for none."""
    if section is None:
        return ()
    parts = tuple(section.split(".")) if isinstance(section, str) else tuple(section) if isinstance(section, (list, tuple)) else None
    if not parts or not all(isinstance(part, str) and part for part in parts):
        raise TypeError(f"section must be keys with dots between them (\"tool.myapp\") or a list of keys, got {section!r}")
    return parts


def _path(file: File) -> str | os.PathLike[str]:
    return file.path if isinstance(file, OptionalFile) else file
