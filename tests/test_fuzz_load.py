"""
No traceback escapes a load: any dictionary for `from_dict` ends in the instance or a `ConfigError`; any file text
(random text and bytes, valid text one edit away, lone surrogates, huge numbers, odd keys) ends in the instance, a
`ConfigError` or the documented error of a reader (`oracles.LOAD_ERRORS`, raised where cfgcast raises it:
`oracles.documented`), never another exception and never a hang. And every problem at once: data with k independent
mistakes gives k problems (an ignored unknown key is in the warning instead), each at its key path (an item of a list
or a dictionary too: `xs[0]` and `xs[2]`), the same ones in the same order every time. `from_dict` takes typed data, so
its schemas have int `Literal`s too (`TYPED_LEAVES`).
"""
import pytest

pytest.importorskip("hypothesis")

from pathlib import Path
from typing import Any
import time

from hypothesis import given, strategies as st

from cfgcast import Config, ConfigError, ConfigWarning, to_text
from fuzzing.apps import scratch
from fuzzing.oracles import Outcome, outcome, same_outcome
from fuzzing.strategies import TYPED_LEAVES, copy_data, data_for, faulty, schemas

try:
    import yaml  # noqa: F401
    FORMATS = ["json", "toml", "ini", "yaml"]
except ImportError:
    FORMATS = ["json", "toml", "ini"]

#* A load of a small file is far below this: one above it is a hang as far as a user can tell.
SLOW = 10.0


class _Odd:
    """An object no reader makes: what a caller of from_dict may still hand over."""

    def __repr__(self) -> str:
        return "_Odd()"


#* Values of every kind a dictionary may hold, readers' and others: huge numbers, NaN, bytes, lone surrogates, objects.
WILD_VALUES: st.SearchStrategy[Any] = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.integers(min_value = 10 ** 30, max_value = 10 ** 400),
    st.floats(),
    st.text(max_size = 8),
    st.sampled_from(["9" * 5000, "1e999", "-0", "nan", "inf", "true", "no", "\ud800", "2026-02-30", "25:00", "1h1x"]),
    st.binary(max_size = 4),
    st.dates(),
    st.just(_Odd()),
    st.sets(st.integers(), max_size = 2),
    )
WILD_KEYS: st.SearchStrategy[Any] = st.one_of(
    st.text(max_size = 6),
    st.integers(),
    st.none(),
    st.tuples(st.integers()),
    st.sampled_from(["", " ", ".", "a.b", "__class__", "load", "\ud800", "zz-unknown"]),
    )
WILD_DATA: st.SearchStrategy[Any] = st.recursive(
    WILD_VALUES,
    lambda inner: st.one_of(
        st.lists(inner, max_size = 3),
        st.tuples(inner),
        st.dictionaries(WILD_KEYS, inner, max_size = 3),
        ),
    max_leaves = 12,
    )


@st.composite
def _near(draw: st.DrawFn, data: dict[str, Any]) -> dict[str, Any]:
    """Valid data with values swapped for wild ones, at any depth (most bugs are a step from valid data)."""
    data = copy_data(data)
    places: list[tuple[Any, Any]] = []

    def walk(node: Any) -> None:
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else []
        for key, value in list(items):
            places.append((node, key))
            walk(value)

    walk(data)
    for node, key in draw(st.lists(st.sampled_from(places), max_size = 3)) if places else []:
        node[key] = draw(WILD_DATA)
    if draw(st.booleans()):
        data[draw(WILD_KEYS)] = draw(WILD_DATA)
    return data


@pytest.mark.fuzz
@given(st.data())
def test_any_dictionary_ends_in_the_instance_or_a_config_error(data: st.DataObject) -> None:
    schema = data.draw(schemas(leaves = TYPED_LEAVES), label = "schema")
    given_data = data.draw(st.one_of(WILD_DATA, data_for(schema).flatmap(_near)), label = "data")
    result = outcome(lambda: schema.cls.from_dict(given_data), (ConfigError,))
    assert result.error is not None or isinstance(result.value, schema.cls)
    again = outcome(lambda: schema.cls.from_dict(given_data), (ConfigError,))
    assert same_outcome(result, again)


def _edited(text: str) -> st.SearchStrategy[str]:
    """Text one edit away: a character taken out or put in, a line doubled or dropped, the end cut off."""
    lines = text.splitlines(keepends = True)
    at = st.integers(min_value = 0, max_value = max(len(text), 1))
    line = st.integers(min_value = 0, max_value = max(len(lines) - 1, 0))
    return st.one_of(
        at.map(lambda index: text[:index] + text[index + 1:]),
        st.tuples(at, st.sampled_from(list("\"'[]{}=:#,\n\\ -\t\x00")) | st.characters()).map(lambda pair: text[:pair[0]] + pair[1] + text[pair[0]:]),
        line.map(lambda index: "".join(lines[:index + 1] + lines[index:])),
        line.map(lambda index: "".join(lines[:index] + lines[index + 1:])),
        at.map(lambda index: text[:index]),
        )


@st.composite
def _file_bytes(draw: st.DrawFn, schema: Any, cfg_type: str) -> bytes:
    """What a file of this format may hold: valid text edited, any text (lone surrogates too), any bytes, a deep value."""
    kind = draw(st.sampled_from(["edited", "edited", "text", "bytes", "deep"]))
    if kind == "deep":                                              # lists or tables, nested past what a parser recurses
        depth = draw(st.integers(min_value = 1, max_value = 3000))
        key = draw(st.sampled_from(["zz", *schema.cls.__dataclass_fields__]))
        opening = draw(st.sampled_from(["[", "{a = " if cfg_type == "toml" else '{"a": ']))
        value = opening * depth + ("" if opening == "[" else "1") + ("]" if opening == "[" else "}") * depth
        return {"json": f'{{"{key}": {value}}}', "toml": f"{key} = {value}\n", "ini": f"[DEFAULT]\n{key} = {value}\n",
                "yaml": f"{key}: {value}\n"}[cfg_type].encode("utf-8")
    if kind == "bytes":
        return draw(st.binary(max_size = 60))
    if kind == "text":
        return draw(st.text(max_size = 60)).encode("utf-8", "surrogatepass")
    try:
        valid = to_text(schema.cls.from_dict(draw(data_for(schema))), cfg_type, reveal_secrets = True)
    except (ValueError, TypeError):
        valid = ""
    return draw(_edited(valid)).encode("utf-8", "surrogatepass")


@pytest.mark.fuzz
@given(st.data(), st.sampled_from(FORMATS))
def test_any_file_ends_in_the_instance_or_a_documented_error(data: st.DataObject, cfg_type: str) -> None:
    schema = data.draw(schemas(), label = "schema")
    content = data.draw(_file_bytes(schema, cfg_type), label = "file")
    with scratch() as folder:
        file = folder / f"app.{cfg_type}"
        file.write_bytes(content)
        started = time.monotonic()
        result = outcome(lambda: schema.cls.load(file))
        assert time.monotonic() - started < SLOW
        assert result.error is not None or isinstance(result.value, schema.cls)
        assert same_outcome(result, outcome(lambda: schema.cls.load(file)))


@pytest.mark.fuzz
@given(st.data())
def test_every_problem_is_reported_at_once(data: st.DataObject) -> None:
    schema = data.draw(schemas(leaves = TYPED_LEAVES), label = "schema")
    faulty_data, faults = data.draw(faulty(schema), label = "faults")
    result = outcome(lambda: schema.cls.from_dict(copy_data(faulty_data)), (ConfigError,))
    expected = [fault for fault in faults if not fault.warned]
    warned = [fault for fault in faults if fault.warned]
    problems = result.problems
    assert len(problems) == len(expected), (faults, problems)
    by_path = {tuple(problem["loc"][1:]): problem for problem in problems}
    assert len(by_path) == len(problems), problems                  # one problem per key path
    for fault in expected:
        problem = by_path.get(fault.path)
        assert problem is not None, (fault, problems)
        if fault.problem is not None:
            assert problem["type"] == fault.problem, (fault, problem)
        else:
            assert problem["type"] not in ("missing", "unknown", "section"), (fault, problem)
    breaks = any(isinstance(part, str) and "\n" in part for problem in problems for part in problem["loc"])
    if result.error is not None and not breaks:                     # a key with a line break is written as it is
        assert len(str(result.error).split("\n")) == len(expected) + 1
    ignored = [entry for each in result.warned or [] if isinstance(each.message, ConfigWarning) for entry in each.message.errors()]
    assert sorted(tuple(entry["loc"][1:]) for entry in ignored) == sorted(fault.path for fault in warned)
    #* Stable: the same data gives the same problems, in the same order.
    again = outcome(lambda: schema.cls.from_dict(copy_data(faulty_data)), (ConfigError,))
    assert again.problems == problems
    assert same_outcome(result, again)


# ── found by the fuzz tests, kept ───────────────────────────────────────────

class _Named(Config):
    name: str
    port: int = 0


@pytest.mark.parametrize("depth", [3000])
def test_a_deep_dictionary_is_a_config_error(depth: int) -> None:
    nested: Any = []
    for _ in range(depth):
        nested = [nested]
    with pytest.raises(ConfigError):
        _Named.from_dict({"name": nested})
    nested = {}
    for _ in range(depth):
        nested = {"a": nested}
    with pytest.raises(ConfigError):
        _Named.from_dict({"name": "x", "zz": nested})


def test_a_deep_json_file_is_a_config_error(tmp_path: Path) -> None:
    file = tmp_path / "app.json"
    file.write_text('{"name": ' + "[" * 3000 + "]" * 3000 + "}", encoding = "utf-8")
    #* A ConfigError of the data, or where the stack is small (Windows, 3.13) the reader's documented ValueError.
    result: Outcome = outcome(lambda: _Named.load(file))
    assert isinstance(result.error, ConfigError) or str(result.error) == f"{file}: nested too deeply to be read", result.error


@pytest.mark.parametrize(("cfg_type", "depth"), [("yaml", 1000), ("toml", 1000), ("json", 100_000)])
def test_a_file_nested_too_deeply_is_a_documented_error(tmp_path: Path, cfg_type: str, depth: int) -> None:
    #* Nested deeper than the parser goes (PyYAML's composer and tomllib recurse, JSON's C parser overflows its
    #* stack at some 100 000): a ValueError that names the file, not a RecursionError.
    if cfg_type == "yaml":
        pytest.importorskip("yaml")
    file = tmp_path / f"app.{cfg_type}"
    head = {"yaml": "name: ", "toml": "name = ", "json": '{"name": '}[cfg_type]
    file.write_text(head + "[" * depth + "]" * depth + ("}" if cfg_type == "json" else "\n"), encoding = "utf-8")
    result: Outcome = outcome(lambda: _Named.load(file))
    if cfg_type == "json" and isinstance(result.error, ConfigError):
        return                                                      #* a machine whose stack takes it all (a CI runner): read, and refused as data
    assert type(result.error) is ValueError
    assert str(result.error) == f"{file}: nested too deeply to be read"
    assert result.error.__context__ is None or result.error.__suppress_context__


def test_two_deep_files_are_layered(tmp_path: Path) -> None:
    #* Each parses (JSON's parser takes 3000), and their merge goes as deep without a RecursionError.
    file = tmp_path / "app.json"
    file.write_text('{"name": "x", "zz": ' + '{"a": ' * 3000 + "1" + "}" * 3000 + "}", encoding = "utf-8")
    try:
        _Named.load([file])
    except ConfigError:
        pass
    except ValueError:
        pytest.skip("JSON's parser doesn't take 3000 levels on this machine's stack (Windows, 3.13)")
    with pytest.raises(ConfigError, match = "zz"):
        _Named.load([file, file])
