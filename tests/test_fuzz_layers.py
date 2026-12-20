"""
Layering is a plain merge: what a load of files, `section_files`, a secrets directory, `.env` files, the environment and
overrides gives is what `from_dict` gives of the data merged by hand, each key path taking its value from the last layer
that has it (files < `section_files` < `secrets_dir` < `env_file`s < the environment < `overrides`), a list replaced
whole (a list of values, and a list of sections); and `sources_of` names that layer for every key path (a file and its
line, an item's file and its line, a secret's file, a `.env` file and its line, a variable, `overrides`, `(default)`).
The same with a class below another (its fields inherited), with files marked `optional` (absent, or there), and with
`env_prefix`, `env_file` and `secrets_dir` said by the class instead of the load.
"""
import pytest

pytest.importorskip("hypothesis")

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import json

from hypothesis import given, strategies as st
import tomli_w

from cfgcast import Config, field, optional, sources_of
from fuzzing.apps import make_class, scratch
from fuzzing.strategies import NAMES

#* Values a variable, a .env line, a secret's file and a file all hold as they are: the layers are under test, not the readers.
WORDS = st.text(alphabet = "abcxyz019-_", max_size = 6)
SCALARS: dict[str, tuple[Any, st.SearchStrategy[Any], Any]] = {
    "str": (str, WORDS, str),
    "int": (int, st.integers(min_value = -10 ** 6, max_value = 10 ** 6), str),
    "bool": (bool, st.booleans(), lambda value: "true" if value else "false"),
    "float": (float, st.floats(allow_nan = False, allow_infinity = False, width = 32), repr),
    "list[int]": (list[int], st.lists(st.integers(min_value = -99, max_value = 99), max_size = 3), json.dumps),
    }
#* The field of a list of sections (`items_list`: no name NAMES makes), and its items.
ITEMS = "items_list"


class Item(Config):
    """An item of the list of sections: a key every item has, and one with a default."""
    n: int
    s: str = "d"


ITEM_DATA: st.SearchStrategy[list[dict[str, Any]]] = st.lists(
    st.fixed_dictionaries({"n": st.integers(min_value = -99, max_value = 99)}, optional = {"s": WORDS}), max_size = 2,
    )


@dataclass
class Leaf:
    """A key path of the schema, the kind of its value, and its default (None: required)."""
    path: tuple[str, ...]
    kind: str
    default: Any = None


@dataclass
class Layered:
    """A generated schema for layering: the class, its leaves, and the key of its list of sections."""
    cls: type
    leaves: list[Leaf]
    items_key: str


def _default_of(default: Any) -> Any:
    return field(default_factory = lambda: list(default)) if isinstance(default, list) else field(default = default)


@st.composite
def layered_schemas(draw: st.DrawFn) -> Layered:
    """
    Scalar fields (and lists of them) at the top and in one section, a list of sections, `keys = "kebab-case"` now and
    then, now and then below a base class.
    """
    keys = draw(st.sampled_from([None, "kebab-case"]))
    names = draw(st.lists(NAMES.filter(lambda name: not name.endswith("_")), min_size = 2, max_size = 7, unique = True))
    inner_names = draw(st.lists(NAMES.filter(lambda name: not name.endswith("_")), min_size = 1, max_size = 3, unique = True))
    leaves: list[Leaf] = []

    def fields_of(chosen: list[str], prefix: tuple[str, ...], style: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        annotations: dict[str, Any] = {}
        defaults: dict[str, Any] = {}
        for name in chosen:
            kind = draw(st.sampled_from(sorted(SCALARS)))
            annotations[name] = SCALARS[kind][0]
            default = draw(st.one_of(st.none(), SCALARS[kind][1]))
            if default is not None:
                defaults[name] = _default_of(default)
            leaves.append(Leaf((*prefix, name.replace("_", "-") if style else name), kind, default))
        return annotations, defaults

    section_name = names[0]
    inner = make_class(*fields_of(inner_names, (section_name.replace("_", "-") if keys else section_name,), None))
    base_count = draw(st.integers(min_value = 0, max_value = len(names) - 2))
    base_annotations, base_defaults = fields_of(names[1:1 + base_count], (), keys)
    own_annotations, own_defaults = fields_of(names[1 + base_count:], (), keys)
    own_annotations[section_name] = inner
    own_annotations[ITEMS] = list[Item]
    own_defaults[ITEMS] = field(default_factory = list)
    options = {"keys": keys} if keys else {}
    if base_count:
        base = make_class(base_annotations, base_defaults, options = options)
        cls = make_class(own_annotations, own_defaults, base)
    else:
        cls = make_class({**base_annotations, **own_annotations}, {**base_defaults, **own_defaults}, options = options)
    return Layered(cls, leaves, ITEMS.replace("_", "-") if keys else ITEMS)


def _nested(values: dict[tuple[str, ...], Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for path, value in values.items():
        at = out
        for part in path[:-1]:
            at = at.setdefault(part, {})
        at[path[-1]] = value
    return out


def _variable(path: tuple[str, ...]) -> str:
    return "APP_" + "__".join(part.replace("-", "_").upper() for part in path)


#* The layers, lowest first. Each gives some leaves (`secrets`: any kind, as a file's text), the list of sections some of them.
LAYERS = ["json", "toml", "section_files", "secrets", "dotenv1", "dotenv2", "env", "overrides"]
ITEM_LAYERS = ("json", "toml", "section_files", "env", "overrides")


@pytest.mark.fuzz
@given(st.data())
def test_layers_merge_as_a_plain_merge_and_sources_of_names_the_layer(data: st.DataObject) -> None:
    schema = data.draw(layered_schemas(), label = "schema")
    leaves = schema.leaves
    #* Each layer: the leaves it gives (a random subset), and their values. Variables and .env lines are text.
    given_by: dict[str, dict[tuple[str, ...], Any]] = {}
    for kind in LAYERS:
        chosen = [] if kind == "section_files" else data.draw(
            st.lists(st.sampled_from(leaves), max_size = len(leaves), unique_by = lambda leaf: leaf.path), label = kind,
            )
        given_by[kind] = {leaf.path: data.draw(SCALARS[leaf.kind][1]) for leaf in chosen}
    items_by = {kind: data.draw(ITEM_DATA, label = f"items of {kind}") for kind in ITEM_LAYERS if data.draw(st.booleans())}
    #* The base file has every required key no other layer gives, and the section.
    for leaf in leaves:
        if leaf.default is None and not any(leaf.path in given for given in given_by.values()):
            given_by["json"][leaf.path] = data.draw(SCALARS[leaf.kind][1])
    base_data = _nested(given_by["json"])
    toml_data = _nested(given_by["toml"])
    for kind, target in (("json", base_data), ("toml", toml_data)):
        if kind in items_by:
            target[schema.items_key] = items_by[kind]
    for leaf in leaves:
        if len(leaf.path) == 2:
            base_data.setdefault(leaf.path[0], {})
    text_of = {leaf.path: SCALARS[leaf.kind][2] for leaf in leaves}
    #* Where a layer is said: to the load, or by the class (`class App(Config, secrets_dir = ...)`), each drawn.
    on_class = data.draw(st.sets(st.sampled_from(["env_prefix", "env_file", "secrets_dir"])), label = "on the class")
    if "env_file" in on_class:                                      # a class's env_file needs its env_prefix (a TypeError)
        on_class.add("env_prefix")
    with scratch() as folder:
        first = folder / "base.json"
        first.write_text(json.dumps(base_data, indent = 2), encoding = "utf-8")
        second = folder / "prod.toml"
        second.write_text(tomli_w.dumps(toml_data), encoding = "utf-8")
        files: list[Any] = [first, optional(folder / "absent.toml"), data.draw(st.sampled_from([second, optional(second)]), label = "optional")]
        item_files: list[Path] = []
        for index, item in enumerate(items_by.get("section_files", [])):
            suffix = data.draw(st.sampled_from(["json", "toml"]))
            item_file = folder / f"item{index}.{suffix}"
            item_file.write_text(json.dumps(item, indent = 2) if suffix == "json" else tomli_w.dumps(item), encoding = "utf-8")
            item_files.append(item_file)
        secrets = folder / "secrets"
        secrets.mkdir()
        for path, value in given_by["secrets"].items():
            (secrets / "__".join(path)).write_text(text_of[path](value), encoding = "utf-8")
        dotenvs: list[Any] = []
        for kind in ("dotenv1", "dotenv2"):
            dotenv = folder / f"{kind}.env"
            dotenv.write_text("".join(f"{_variable(path)}='{text_of[path](value)}'\n" for path, value in given_by[kind].items()), encoding = "utf-8")
            dotenvs.append(dotenv)
        dotenvs.insert(data.draw(st.integers(0, 2), label = "absent .env at"), optional(folder / "absent.env"))
        env = {_variable(path): text_of[path](value) for path, value in given_by["env"].items()}
        if "env" in items_by:
            env[_variable((schema.items_key,))] = json.dumps(items_by["env"])
        overrides = _nested(given_by["overrides"])
        if "overrides" in items_by:
            overrides[schema.items_key] = items_by["overrides"]
        options: dict[str, Any] = {"env_prefix": "APP_", "env_file": dotenvs, "secrets_dir": secrets}
        cls = make_class({}, {}, schema.cls, {name: options[name] for name in on_class}) if on_class else schema.cls
        loaded = cls.load(
            files, env = env, overrides = overrides,
            section_files = {schema.items_key: item_files} if "section_files" in items_by else None,
            **{name: value for name, value in options.items() if name not in on_class},
            )
        #* The reference: the last layer that gives a key path wins; a list is replaced whole.
        merged: dict[tuple[str, ...], Any] = {}
        winner: dict[tuple[str, ...], str] = {}
        for kind in LAYERS:
            for path, value in given_by[kind].items():
                merged[path] = value
                winner[path] = kind
            if kind in items_by:
                merged[(schema.items_key,)] = items_by[kind]
                winner[(schema.items_key,)] = kind
        reference = _nested(merged)
        for leaf in leaves:
            if len(leaf.path) == 2:
                reference.setdefault(leaf.path[0], {})
        expected = cls.from_dict(reference)
        assert loaded == expected
        sources = sources_of(loaded)
        names = {"json": f"{first}:", "toml": f"{second}:", "dotenv1": f"{folder / 'dotenv1.env'}:", "dotenv2": f"{folder / 'dotenv2.env'}:"}

        def said(source: str, kind: str, variable: str, at: str) -> None:
            if kind in names:
                assert source.startswith(names[kind]) and source[len(names[kind]):].isdigit(), (at, kind, source)
            elif kind == "secrets":
                assert source == str(secrets / "__".join(at.split("."))), (at, source)
            elif kind == "env":
                assert source == variable, (at, source)
            else:
                assert source == "overrides", (at, kind, source)

        for leaf in leaves:
            at = ".".join(leaf.path)
            kind = winner.get(leaf.path)
            if kind is None:
                assert sources[at] == "(default)", (leaf, sources[at])
            else:
                said(sources[at], kind, _variable(leaf.path), at)
        #* Each item's keys: the layer that gave the list (an item's own file under section_files), or its default.
        kind = winner.get((schema.items_key,))
        items = [] if kind is None else items_by[kind]
        assert {key for key in sources if key.startswith(f"{schema.items_key}[")} == {
            f"{schema.items_key}[{index}].{key}" for index in range(len(items)) for key in ("n", "s")
            }
        for index, item in enumerate(items):
            for key in ("n", "s"):
                at = f"{schema.items_key}[{index}].{key}"
                assert kind is not None
                if key not in item:
                    assert sources[at] == "(default)", (at, sources[at])
                elif kind == "section_files":
                    assert sources[at].startswith(f"{item_files[index]}:") and sources[at].rpartition(":")[2].isdigit(), (at, sources[at])
                else:
                    said(sources[at], kind, _variable((schema.items_key,)), at)
