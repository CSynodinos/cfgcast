"""
A line given for a key is that key's line, or none (a wrong line is worse than none): for every problem with a line
(`ctx["line"]`), and every `file:line` of `sources_of`, the line defines a key of the path (the deepest, or one above it:
a key without a line of its own takes that of the nearest key above it), as the format writes that key (`"key":`,
`key =`, `[a.key]`, `key:`); a list item's line is at or after its list's key.
"""
import pytest

pytest.importorskip("hypothesis")

from typing import Any
import json
import re

from hypothesis import given, strategies as st
import tomli_w

from cfgcast import ConfigError, sources_of, to_dict, write
from fuzzing.apps import scratch
from fuzzing.oracles import outcome
from fuzzing.strategies import copy_data, data_for, schemas

try:
    import yaml
    FORMATS = ["json", "toml", "ini", "yaml"]
except ImportError:
    yaml = None
    FORMATS = ["json", "toml", "ini"]


def _forms(key: str) -> set[str]:
    """How a key may be written: as it is, and as each writer spells it (quoted, escaped)."""
    found = {key, json.dumps(key), json.dumps(key, ensure_ascii = False), repr(key), f"'{key}'"}
    try:
        found.add(tomli_w.dumps({key: 0})[:-len(" = 0\n")])
    except Exception:
        pass
    if yaml is not None:
        found.add(yaml.safe_dump({key: None}, allow_unicode = True, width = 1 << 30)[:-len(": null\n")])
    return {form for form in found if form}


def _defines(line: str, key: str) -> bool:
    """Whether a line writes this key: `key:`, `key =`, `[a.key]` (or `[key.b]`: a table made by the header below it), `? key`."""
    header = line.strip().startswith("[")
    if line.strip().startswith("?") and any(char in key for char in "\n\r\x85\u2028\u2029"):
        return True                                     # YAML's explicit key over several lines: its first one
    #* The key starts the line or follows what may stand before a key (a space, a quote, `{`, `,`, `.`, `[`): `a` is not
    #* defined by `beta = 1`.
    return any(
        re.search(r"(^|[\s\"'{,.\[])" + re.escape(form) + (r"\s*(:|=|\]|\.)" if header else r"\s*(:|=|\])"), line)
        or line.strip() == f"? {form}"
        for form in _forms(key)
        )


def check_line(text: str, line: int, path: list[Any], shown: str, also: tuple[str, ...] = (), cfg_type: str = "") -> None:
    """
    An `AssertionError` if `line` (1-based) of `text` is not a line of the key path `path` (or of one of the keys
    `also`: what a dotted key may be). YAML's lines are YAML's: a NEL, a line or paragraph separator ends one too
    (PyYAML counts them, as the spec says; an editor may not show them).
    """
    lines = re.split(r"\r\n|[\n\r\x85\u2028\u2029]", text) if cfg_type == "yaml" else text.split("\n")
    assert 1 <= line <= len(lines), shown
    keys = [part for part in path if isinstance(part, str)] + list(also)
    assert keys, shown
    here = lines[line - 1]
    if any(_defines(here, key) for key in keys):
        return
    #* A list item (`- 1`, `{`, a value on a line of its own), or a key in one without a line of its own: at or after
    #* the line of the list's key.
    items = [index for index, part in enumerate(path) if isinstance(part, int)]
    lists = [index for index, part in enumerate(path[:items[-1]]) if isinstance(part, str)] if items else []
    assert lists, f"line {line} ({here!r}) is no line of {path}: {shown}"
    assert any(_defines(before, path[lists[-1]]) for before in lines[:line]), shown


def _dumped(data: dict[str, Any], cfg_type: str) -> str:
    if cfg_type == "json":
        return json.dumps(data, indent = 2, ensure_ascii = False)
    if cfg_type == "toml":
        return tomli_w.dumps(_no_none(data))
    return yaml.safe_dump(data, allow_unicode = True, sort_keys = False)


def _no_none(data: Any) -> Any:
    if isinstance(data, dict):
        return {key: _no_none(value) for key, value in data.items() if value is not None}
    if isinstance(data, list):
        return [_no_none(value) for value in data if value is not None]
    return data


@st.composite
def _broken(draw: st.DrawFn, plain: dict[str, Any]) -> dict[str, Any]:
    """Plain data with one to four mistakes anywhere: a value swapped for a wrong one, a key dropped, a key added."""
    data = copy_data(plain)
    places: list[tuple[Any, Any]] = []

    def walk(node: Any) -> None:
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else []
        for key, value in list(items):
            places.append((node, key))
            walk(value)

    walk(data)
    for node, key in draw(st.lists(st.sampled_from(places), min_size = 1, max_size = 4, unique_by = lambda place: (id(place[0]), place[1]))) if places else []:
        action = draw(st.sampled_from(["wrong", "drop", "add"]))
        if action == "wrong":
            node[key] = {"nested": [1, "x"]}
        elif action == "drop" and isinstance(node, dict):
            node.pop(key, None)
        elif isinstance(node, dict):
            node["zz-unknown"] = 1
    return data


@pytest.mark.fuzz
@given(st.data(), st.sampled_from([cfg_type for cfg_type in FORMATS if cfg_type != "ini"]))
def test_a_problem_s_line_is_its_key_s_line(data: st.DataObject, cfg_type: str) -> None:
    schema = data.draw(schemas(), label = "schema")
    plain = to_dict(schema.cls.from_dict(data.draw(data_for(schema))), plain = True, reveal_secrets = True)
    broken = data.draw(_broken(plain), label = "data")
    with scratch() as folder:
        file = folder / f"app.{cfg_type}"
        text = _dumped(broken, cfg_type)
        file.write_text(text, encoding = "utf-8")
        result = outcome(lambda: schema.cls.load(file), (ConfigError,))
    for problem in result.problems:
        line = (problem.get("ctx") or {}).get("line")
        if line is not None:
            check_line(text, line, problem["loc"][1:], f"{problem}\n{text}", cfg_type = cfg_type)


@pytest.mark.fuzz
@given(st.data(), st.sampled_from(FORMATS))
def test_sources_of_gives_each_key_s_line(data: st.DataObject, cfg_type: str) -> None:
    schema = data.draw(schemas(), label = "schema")
    written = schema.cls.from_dict(data.draw(data_for(schema)))
    with scratch() as folder:
        file = folder / f"app.{cfg_type}"
        try:
            write(written, file)
        except (ValueError, TypeError):                     # what a format can't hold: test_fuzz_round_trip's
            return
        result = outcome(lambda: schema.cls.load(file))
        if result.error is not None:                        # written and not loaded: test_fuzz_round_trip's known cases
            return
        loaded = result.value
        text = file.read_text(encoding = "utf-8")
    for key, source in sources_of(loaded).items():
        if source == "(default)":
            continue
        name, _, line = source.rpartition(":")
        assert name == str(file) and line.isdigit(), source
        path = re.findall(r"\[(\d+)\]|([^.\[\]]+)", key)
        parts: list[Any] = [int(index) if index else part for index, part in path]
        #* A key with a dot in it can't be told apart in the text of sources_of: any run of its dotted pieces may be a key.
        pieces = [part for part in parts if isinstance(part, str)]
        also = tuple(".".join(pieces[start:end]) for start in range(len(pieces)) for end in range(start + 2, len(pieces) + 1))
        check_line(text, int(line), parts, f"{key} -> {source}\n{text}", also, cfg_type)
