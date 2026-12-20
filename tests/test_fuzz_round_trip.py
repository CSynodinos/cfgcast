"""
What is written loads back: a generated configuration, `write` then `load`, in each format, is the configuration
written. What a format can't hold is refused before anything is written (a `ValueError` / `TypeError` that names a key),
never written wrong: the directory is as it was, an old file there untouched. `to_text` is what `write` writes (with
`reveal_secrets`), and refuses what it refuses. Loaded back is the same exactly (`fuzzing.exact`: an aware datetime's
offset, a `Decimal`'s exponent, the sign of a zero, each value's type), not only `==`.

Five cases the fuzz test found (2026-12-20), each a test below, are fixed: in TOML and ini a `None` the file wouldn't
give back (a required `x: T | None`) and in ini a list of sections, empty or not, are refused up front; in TOML a table
whose every value is `None` is written (an empty table); in ini a section's name with a line break is refused; in ini
a dictionary of lists is read back (`read_ini` splits a list in a dictionary too).
"""
import pytest

pytest.importorskip("hypothesis")

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
import os

from hypothesis import assume, given, strategies as st

from cfgcast import Config, to_dict, to_text, write
from fuzzing.apps import scratch
from fuzzing.exact import exact, section_holds
from fuzzing.oracles import outcome
from fuzzing.strategies import Schema, data_for, schemas

try:
    import yaml  # noqa: F401
    FORMATS = ["json", "toml", "ini", "yaml"]
except ImportError:
    FORMATS = ["json", "toml", "ini"]


def _paths_in(data: Any, path: tuple[Any, ...] = ()) -> set[str]:
    """
    Every key path of the data, at any depth, as a refusal writes it: `db.port`, `servers[1].port` (`_where`), and
    dotted with the index as a part (ini's sections: `servers.1.port`). Never the empty path.
    """
    found: set[str] = set()
    if path:
        found.add("".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in path).removeprefix("."))
        found.add(".".join(str(part) for part in path))
    if isinstance(data, dict):
        for key, value in data.items():
            found |= _paths_in(value, (*path, key))
    elif isinstance(data, (list, tuple)):
        for index, value in enumerate(data):
            found |= _paths_in(value, (*path, index))
    return found


def _names_a_key(message: str, data: Any) -> bool:
    """The message starts with a key path of the data (or ini's own names of the top level), then `: `."""
    return any(message.startswith(f"{path}: ") for path in _paths_in(data) | {"(the top level)", "DEFAULT"})


@pytest.mark.fuzz
@given(st.data(), st.sampled_from(FORMATS))
def test_what_is_written_loads_back_or_is_refused_up_front(data: st.DataObject, cfg_type: str) -> None:
    schema = data.draw(schemas(), label = "schema")
    raw = data.draw(data_for(schema), label = "data")
    written = schema.cls.from_dict(raw)
    #* The round trip starts from `from_dict`: what it made is what the generator gave, or a bug there is invisible.
    assert (differs := section_holds(written, raw, schema)) is None, differs
    with scratch() as folder:
        file = folder / f"app.{cfg_type}"
        old = b"old = 1\n"
        file.write_bytes(old)
        result = outcome(lambda: write(written, file), (ValueError, TypeError))
        text = outcome(lambda: to_text(written, cfg_type, reveal_secrets = True), (ValueError, TypeError))
        if result.error is not None:
            #* Refused: up front, the old file as it was and nothing beside it; a key is named; to_text refuses too.
            assert os.listdir(folder) == [file.name], os.listdir(folder)
            assert file.read_bytes() == old
            message = str(result.error)
            assert _names_a_key(message, to_dict(written)), message
            assert type(text.error) is type(result.error) and str(text.error) == message
            return
        assert text.error is None, text.error
        assert os.listdir(folder) == [file.name], os.listdir(folder)
        assert file.read_bytes() == text.value.encode("utf-8")
        loaded = schema.cls.load(file)
        assert exact(loaded) == exact(written), f"{cfg_type}:\n{file.read_text(encoding = 'utf-8')}"


@pytest.mark.fuzz
@given(st.data())
def test_every_format_agrees_with_every_other(data: st.DataObject) -> None:
    """What loads back in two formats is the same configuration both times (a second check of the readers' coercions)."""
    schema = data.draw(schemas(), label = "schema")
    raw = data.draw(data_for(schema), label = "data")
    written = schema.cls.from_dict(raw)
    loaded: dict[str, Any] = {}
    with scratch() as folder:
        for cfg_type in FORMATS:
            file = folder / f"app.{cfg_type}"
            try:
                write(written, file)
            except (ValueError, TypeError):
                continue
            loaded[cfg_type] = schema.cls.load(file)
    assert all(exact(value) == exact(written) for value in loaded.values()), loaded


class Edges(Config):
    zero: float
    zeros: list[float]
    tenth: Decimal
    hundred: Decimal
    nothing: Decimal
    at: datetime
    naive: datetime
    noon: time


@pytest.mark.parametrize("cfg_type", FORMATS)
def test_what_equal_doesnt_tell_loads_back_exactly(tmp_path: Path, cfg_type: str) -> None:
    """
    The values `==` takes for others, each in every format: the fuzz test's examples may miss them (a -0.0 in a float
    field is rare), so they are here by hand: a zero's sign, a `Decimal`'s exponent, an aware datetime's offset.
    """
    written = Edges(
        zero = -0.0, zeros = [-0.0, 0.0], tenth = Decimal("1.10"), hundred = Decimal("1E+2"), nothing = Decimal("-0"),
        at = datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo = timezone(timedelta(hours = 5, minutes = 30))),
        naive = datetime(2026, 1, 2), noon = time(12, 0, 0, 1),
        )
    file = tmp_path / f"app.{cfg_type}"
    write(written, file)
    assert exact(Edges.load(file)) == exact(written), file.read_text(encoding = "utf-8")


# ── found by the fuzz test above, and fixed ──────────────────────────────────

class Inner(Config):
    port: int = 0


class Nullable(Config):
    port: int | None                                     # required, and None is a value it takes


class Servers(Config):
    servers: list[Inner]


class Maybe(Config):
    port: int | None = None


class WithMaybe(Config):
    db: Maybe


class ByName(Config):
    by_name: dict[str, Inner]


class Five(Config):
    port: int | None = 5                                 # None is a value it takes, but not its default


class WithNullable(Config):
    db: Nullable


class Deeper(Config):
    outer: WithMaybe


@pytest.mark.parametrize("cfg_type", ["toml", "ini"])
def test_a_none_the_file_wouldnt_give_back_is_refused_up_front(tmp_path: Path, cfg_type: str) -> None:
    """TOML and ini have no null: a `None` is left out, so one whose field has no default (or another) is refused."""
    name = {"toml": "TOML", "ini": "ini"}[cfg_type]
    file = tmp_path / f"app.{cfg_type}"
    for written, given in ((Nullable(port = None), "the key is required"), (Five(port = None), "loading would give its default")):
        expected = (
            f"port: {name} has no null, so a None is left out of the file, and {given}: "
            f"write JSON or YAML, or give the field a default of None"
            )
        with pytest.raises(ValueError) as refused:
            write(written, file)
        assert str(refused.value) == expected
        with pytest.raises(ValueError) as shown:
            to_text(written, cfg_type)
        assert str(shown.value) == expected
        assert os.listdir(tmp_path) == []
    with pytest.raises(ValueError, match = r"^db\.port: .* the key is required"):
        write(WithNullable(db = Nullable(port = None)), file)
    write(Maybe(port = None), file)                       # a default of None: left out, and loading gives it back
    assert Maybe.load(file) == Maybe(port = None)


@pytest.mark.parametrize("servers", [[], [Inner()]])
def test_a_list_of_sections_is_refused_in_ini_empty_or_not(tmp_path: Path, servers: list[Inner]) -> None:
    file = tmp_path / "app.ini"
    with pytest.raises(ValueError) as refused:
        write(Servers(servers = servers), file)
    assert str(refused.value) == "servers: ini can't hold a list of sections: use JSON, TOML or YAML for this configuration"
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("cfg_type", FORMATS)
def test_a_section_of_nones_loads_back(tmp_path: Path, cfg_type: str) -> None:
    """TOML writes the header of a table whose every value is `None` (an empty table), so the section is there."""
    file = tmp_path / f"app.{cfg_type}"
    for written in (WithMaybe(db = Maybe()), Deeper(outer = WithMaybe(db = Maybe()))):
        write(written, file)
        assert type(written).load(file) == written
    if cfg_type == "toml":
        write(WithMaybe(db = Maybe()), file)
        assert file.read_text(encoding = "utf-8") == "[db]\n"


@pytest.mark.parametrize("name", ["a\nb", "a\rb", "a\r\nb", "a\x0bb", "a\x85b", "a\u2028b"])
def test_a_section_name_with_a_line_break_is_refused_in_ini(tmp_path: Path, name: str) -> None:
    file = tmp_path / "app.ini"
    with pytest.raises(ValueError) as refused:
        write(ByName(by_name = {name: Inner()}), file)
    assert str(refused.value) == f"by_name: {name!r} can't be an ini section name: it has a line break"
    assert os.listdir(tmp_path) == []


class ListsByName(Config):
    names: dict[str, list[str]]


def test_a_dictionary_of_lists_loads_back_from_ini(tmp_path: Path) -> None:
    """
    Found by the fuzz test: `write` puts the list in the dictionary's section as `k = x, y`, but `read_ini` splits a
    list only where the field is one (`_split_lists`), not in a dictionary of values: `names.k: expected type: 'list',
    got type 'str'`. Fixed: the reader splits a list in a dictionary too (`_readers._split_in`).
    """
    file = tmp_path / "app.ini"
    written = ListsByName(names = {"k": ["x", "y"]})
    write(written, file)
    assert exact(ListsByName.load(file)) == exact(written)
