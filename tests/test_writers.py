"""The writers: a dictionary in, a file out, read back by the readers as it was (`_writers`)."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path, PurePosixPath
from uuid import UUID
import importlib.util
import sys

import pytest

from enforced.data_types import Port, SecretStr
from cfgcast._readers import read_ini, read_json, read_toml, read_yaml
from cfgcast._writers import WRITERS, _plain, write_ini, write_json, write_toml, write_yaml

#* Strings a YAML reader (1.1 or 1.2) would take for something else, or that need quoting anyway.
TRICKY = ["no", "on", "Yes", "08", "007", "1e3", "1_000", "1:20", "null", "~", "", " lead", "trail ", "a: b",
          "a #b", "#x", "-x", "x:", "2026-10-17", "'q'", '"dq"', "tab\there", "line\nbreak", "uni ✓ é",
          "back\\slash", "{a}", "[a]", "*star", "&amp", "!bang", "%pct", "@at", "`tick", "|pipe", ">gt",
          "?q", ".inf", "+1", "-1.5", "0x1F", "0o7", "true", "False", "<<", "=",
          "del\x7f", "nel\x85here", "sep\u2028here", "\ufeffbom", "emoji 🙂"]

DATA = {
    "name": "shop", "debug": False, "port": 8080, "ratio": 0.25, "big": 1e16, "small": 1e-5,
    "tags": ["a", "b"], "ports": [80, 443], "empty": [],
    "db": {"host": "h", "pool": {"size": 2, "timeout": 30.5}, "replica": {"read_only": True}},
    "nothing": {},
    }


@pytest.fixture(params = ["json", "toml", "yaml"])
def nested_format(request):
    if request.param == "yaml":
        pytest.importorskip("yaml")
    return request.param


READERS = {"json": read_json, "toml": read_toml, "yaml": read_yaml}


def test_json_toml_and_yaml_round_trip(tmp_path, nested_format):
    path = tmp_path / f"x.{nested_format}"
    WRITERS[nested_format](path, DATA)
    assert READERS[nested_format](path) == DATA


def test_tricky_strings_round_trip(tmp_path, nested_format):
    path = tmp_path / f"x.{nested_format}"
    WRITERS[nested_format](path, {"s": TRICKY, "keys": {text: 1 for text in TRICKY if text}})
    back = READERS[nested_format](path)
    assert back["s"] == TRICKY and list(back["keys"]) == [text for text in TRICKY if text]


def test_yaml_is_read_the_same_by_plain_pyyaml(tmp_path):
    yaml = pytest.importorskip("yaml")
    path = tmp_path / "x.yaml"
    write_yaml(path, {"s": TRICKY, **DATA})
    assert yaml.safe_load(path.read_text(encoding = "utf-8")) == {"s": TRICKY, **DATA}      # YAML 1.1 readers get strings too


def test_floats_and_infinities(tmp_path):
    values = [0.0, -0.0, 1.5, 1e16, 1e-5, -2.5e-300, float("inf"), float("-inf")]
    write_toml(tmp_path / "x.toml", {"v": values})
    assert read_toml(tmp_path / "x.toml")["v"] == values
    pytest.importorskip("yaml")
    write_yaml(tmp_path / "x.yaml", {"v": values})
    assert read_yaml(tmp_path / "x.yaml")["v"] == values


def test_json_refuses_nan(tmp_path):
    with pytest.raises(ValueError):
        write_json(tmp_path / "x.json", {"v": float("nan")})
    assert not (tmp_path / "x.json").exists()


def test_toml_tables_and_arrays_of_tables(tmp_path):
    data = {"servers": [{"name": "a", "tls": {"on": True}}, {"name": "b"}], "mixed": [1, {"a": 1}]}
    write_toml(tmp_path / "x.toml", data)
    text = (tmp_path / "x.toml").read_text()
    assert "[[servers]]" in text and "[servers.tls]" in text
    assert read_toml(tmp_path / "x.toml") == data


def test_toml_leaves_out_none_and_refuses_it_in_a_list(tmp_path):
    write_toml(tmp_path / "x.toml", {"a": None, "b": 1})
    assert read_toml(tmp_path / "x.toml") == {"b": 1}
    with pytest.raises(ValueError, match = "no null"):
        write_toml(tmp_path / "y.toml", {"l": [1, None]})


def test_null_in_json_and_yaml(tmp_path):
    write_json(tmp_path / "x.json", {"a": None})
    assert read_json(tmp_path / "x.json") == {"a": None}
    pytest.importorskip("yaml")
    write_yaml(tmp_path / "x.yaml", {"a": None, "l": [None]})
    assert read_yaml(tmp_path / "x.yaml") == {"a": None, "l": [None]}


# ── ini ─────────────────────────────────────────────────────────────────────

def test_ini_layout_and_round_trip(tmp_path):
    from cfgcast import Config

    class Pool(Config):
        size: int
        hosts: list[str]

    class Db(Config):
        host: str
        pool: Pool

    class App(Config):
        name: str
        tags: list[str]
        none: list[str]
        db: Db

    data = {"name": "shop", "tags": ["a", "b"], "none": [], "db": {"host": "h", "pool": {"size": 2, "hosts": ["x", "y"]}}}
    write_ini(tmp_path / "x.ini", data)
    text = (tmp_path / "x.ini").read_text()
    assert text.startswith("[DEFAULT]\n") and "[db]\n" in text and "[db.pool]\n" in text and "none =\n" in text
    back = read_ini(tmp_path / "x.ini", App)
    assert back == {"name": "shop", "tags": ["a", "b"], "none": [], "db": {"host": "h", "pool": {"size": "2", "hosts": ["x", "y"]}}}


def test_ini_writes_booleans_lower_case_and_skips_none(tmp_path):
    write_ini(tmp_path / "x.ini", {"a": True, "b": False, "c": None, "pct": "100%"})
    assert (tmp_path / "x.ini").read_text() == "[DEFAULT]\na = true\nb = false\npct = 100%\n"


@pytest.mark.parametrize("data, reason", [
    ({"s": "line\nbreak"}, "line break"),
    ({"s": " lead"}, "spaces around"),
    ({"l": ["a,b"]}, "comma"),
    ({"l": [{"a": 1}]}, "list of sections"),
    ({"l": [[1]]}, "list of list"),
    ({"DEFAULT": {"a": 1}}, "DEFAULT"),
    ({"a.b": {"c": 1}}, "section name"),
    ({"k=y": 1}, "ini key"),
    ({"[k": 1}, "ini key"),
    ], ids = str)
def test_ini_refuses_what_it_cannot_hold(tmp_path, data, reason):
    with pytest.raises(ValueError, match = reason):
        write_ini(tmp_path / "x.ini", data)
    assert not (tmp_path / "x.ini").exists()                        # nothing written


# ── what every writer is handed ─────────────────────────────────────────────

class Colour(Enum):
    RED = "red"


def test_plain_turns_subclasses_and_a_few_types_into_built_ins():
    plain = _plain({"secret": SecretStr("real-text"), "port": Port(80), "colour": Colour.RED,
                    "path": PurePosixPath("/etc/x"), "amount": Decimal("1.50"),
                    "id": UUID(int = 1), "set": frozenset({1}), "tuple": (1, 2), "flag": True})
    assert plain == {"secret": "real-text", "port": 80, "colour": "red", "path": "/etc/x", "amount": "1.50",
                     "id": "00000000-0000-0000-0000-000000000001", "set": [1], "tuple": [1, 2], "flag": True}
    assert type(plain["secret"]) is str and type(plain["port"]) is int and type(plain["flag"]) is bool


def test_a_secret_is_written_as_its_real_text(tmp_path):
    for fmt, reader in (("json", read_json), ("toml", read_toml)):
        WRITERS[fmt](tmp_path / f"x.{fmt}", {"key": SecretStr("real-text")})
        assert reader(tmp_path / f"x.{fmt}") == {"key": "real-text"}
        assert "*" not in (tmp_path / f"x.{fmt}").read_text()


def test_what_no_format_can_hold_is_a_type_error_before_the_file_is_opened(tmp_path):
    for fmt in ("json", "toml", "ini", "yaml"):
        with pytest.raises(TypeError, match = "can't be written"):
            WRITERS[fmt](tmp_path / f"x.{fmt}", {"when": object()})
        with pytest.raises(TypeError, match = "key for a configuration file"):
            WRITERS[fmt](tmp_path / f"y.{fmt}", {(1, 2): "x"})
        assert not (tmp_path / f"x.{fmt}").exists() and not (tmp_path / f"y.{fmt}").exists()


def test_every_format_has_a_writer():
    assert set(WRITERS) == {"json", "toml", "ini", "yaml"}


def test_files_end_with_a_newline_and_use_unix_line_ends(tmp_path):
    for fmt in ("json", "toml", "ini", "yaml"):
        if fmt == "yaml" and importlib.util.find_spec("yaml") is None:      # without PyYAML: the others only
            continue
        WRITERS[fmt](tmp_path / f"x.{fmt}", {"a": 1, "s": {"b": 2}})
        raw = (tmp_path / f"x.{fmt}").read_bytes()
        assert raw.endswith(b"\n") and b"\r\n" not in raw, fmt


def test_empty_data(tmp_path):
    write_json(tmp_path / "x.json", {})
    assert read_json(tmp_path / "x.json") == {}
    write_toml(tmp_path / "x.toml", {})
    assert read_toml(tmp_path / "x.toml") == {}
    pytest.importorskip("yaml")
    write_yaml(tmp_path / "x.yaml", {})
    assert read_yaml(tmp_path / "x.yaml") == {}


def _unused(_: Path) -> None: ...


# ── dates and times ─────────────────────────────────────────────────────────

WHEN = {
    "day": date(2026, 10, 17),
    "at": datetime(2026, 10, 17, 12, 30, 5),
    "exact": datetime(2026, 10, 17, 12, 30, 5, 123456, tzinfo = timezone(timedelta(hours = 2))),
    "utc": datetime(2026, 10, 17, 12, 30, tzinfo = timezone.utc),
    "clock": time(2, 15),
    "days": [date(2026, 1, 1), date(2026, 12, 31)],
    "in": {"day": date(2000, 2, 29)},
    }


def test_toml_writes_dates_and_times_as_its_own_literals(tmp_path):
    write_toml(tmp_path / "x.toml", WHEN)
    text = (tmp_path / "x.toml").read_text()
    assert "day = 2026-10-17\n" in text and "at = 2026-10-17 12:30:05\n" in text and "clock = 02:15:00\n" in text
    assert "exact = 2026-10-17 12:30:05.123456+02:00\n" in text and "days = [2026-01-01, 2026-12-31]\n" in text
    assert read_toml(tmp_path / "x.toml") == WHEN                   # the same objects back, offsets included


def test_toml_writes_a_time_with_an_offset_as_text(tmp_path):
    write_toml(tmp_path / "x.toml", {"clock": time(2, 15, tzinfo = timezone.utc)})
    assert read_toml(tmp_path / "x.toml") == {"clock": "02:15:00+00:00"}       # TOML's time has no offset


def test_yaml_writes_dates_bare_and_a_time_quoted(tmp_path):
    pytest.importorskip("yaml")
    write_yaml(tmp_path / "x.yaml", WHEN)
    text = (tmp_path / "x.yaml").read_text()
    assert "day: 2026-10-17\n" in text and "clock: '02:15:00'\n" in text and "  - 2026-01-01\n" in text
    assert read_yaml(tmp_path / "x.yaml") == {**WHEN, "clock": "02:15:00"}    # a date and a datetime back


def test_json_and_ini_write_dates_as_iso_text(tmp_path):
    write_json(tmp_path / "x.json", WHEN)
    assert read_json(tmp_path / "x.json") == {
        "day": "2026-10-17", "at": "2026-10-17T12:30:05", "exact": "2026-10-17T12:30:05.123456+02:00",
        "utc": "2026-10-17T12:30:00+00:00", "clock": "02:15:00", "days": ["2026-01-01", "2026-12-31"],
        "in": {"day": "2000-02-29"}}
    write_ini(tmp_path / "x.ini", WHEN)
    assert read_ini(tmp_path / "x.ini") == {
        "day": "2026-10-17", "at": "2026-10-17T12:30:05", "exact": "2026-10-17T12:30:05.123456+02:00",
        "utc": "2026-10-17T12:30:00+00:00", "clock": "02:15:00", "days": "2026-01-01, 2026-12-31",
        "in": {"day": "2000-02-29"}}


def test_json_still_refuses_what_is_no_configuration_value(tmp_path):
    with pytest.raises(TypeError, match = "can't be written"):
        write_json(tmp_path / "x.json", {"a": object()})
    assert not (tmp_path / "x.json").exists()


# ── found by review ─────────────────────────────────────────────────────────

def test_keys_that_are_no_text_are_written_as_loading_reads_them_back(tmp_path):
    class Colour(Enum):
        RED = "red"

    data = {"by_number": {1: "a", 2.5: "b"}, "by_flag": {True: "yes"}, "by_enum": {Colour.RED: 1},
            "by_day": {date(2026, 1, 1): 1}, "by_id": {UUID(int = 1): 1}}
    write_json(tmp_path / "x.json", data)
    assert read_json(tmp_path / "x.json") == {
        "by_number": {"1": "a", "2.5": "b"}, "by_flag": {"true": "yes"}, "by_enum": {"red": 1},
        "by_day": {"2026-01-01": 1}, "by_id": {"00000000-0000-0000-0000-000000000001": 1}}
    write_toml(tmp_path / "x.toml", data)
    assert read_toml(tmp_path / "x.toml") == read_json(tmp_path / "x.json")


def test_a_file_that_was_there_is_kept_when_the_text_cannot_be_encoded(tmp_path):
    for fmt in ("json", "toml", "ini"):                             # YAML writes it as an escape ("\\uDCFF")
        path = tmp_path / f"keep.{fmt}"
        path.write_text("as it was")
        with pytest.raises(UnicodeEncodeError):
            WRITERS[fmt](path, {"s": "bad\udcff"})                  # a lone surrogate is no UTF-8
        assert path.read_text() == "as it was"


def test_files_are_written_with_unix_line_ends(tmp_path):
    write_toml(tmp_path / "x.toml", {"a": 1, "b": {"c": 2}})
    assert (tmp_path / "x.toml").read_bytes() == b"a = 1\n\n[b]\nc = 2\n"


def test_ini_messages_never_hold_the_value(tmp_path):
    for data in ({"s": " hunter2"}, {"l": ["hunter2,x"]}, {"s": "hunter2\nx"}):
        with pytest.raises(ValueError) as info:
            write_ini(tmp_path / "x.ini", data)
        assert "hunter2" not in str(info.value)


def test_ini_refuses_a_list_of_one_empty_text(tmp_path):
    with pytest.raises(ValueError, match = "empty"):
        write_ini(tmp_path / "x.ini", {"l": [""]})
    write_ini(tmp_path / "x.ini", {"l": ["", "a"]})                 # two items: the comma tells them apart
    assert read_ini(tmp_path / "x.ini")["l"] == ", a"


# ── a file is written whole or not at all (_save) ───────────────────────────

def _temporaries(directory: Path) -> list[str]:
    return [path.name for path in directory.iterdir() if path.name.endswith(".tmp")]


@pytest.mark.parametrize("broken", ["fsync", "replace"])
def test_an_error_while_writing_leaves_the_old_file_and_no_temporary_one(tmp_path, monkeypatch, broken):
    import os

    def fails(*_, **__):
        raise OSError(28, "No space left on device")

    path = tmp_path / "x.json"
    path.write_text("old")
    monkeypatch.setattr(os, broken, fails)
    with pytest.raises(OSError, match = "No space left"):
        write_json(path, {"a": 1})
    monkeypatch.undo()
    assert path.read_text() == "old" and _temporaries(tmp_path) == []


def test_an_error_while_writing_a_new_file_leaves_nothing(tmp_path, monkeypatch):
    import os

    def fails(*_, **__):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", fails)
    with pytest.raises(OSError):
        write_toml(tmp_path / "new.toml", {"a": 1})
    monkeypatch.undo()
    assert list(tmp_path.iterdir()) == []


def _recorded_fsyncs(monkeypatch, fail_on_directory: bool = False) -> list[str]:
    """Each fsync as "file" or "directory", in order; with `fail_on_directory`, the directory's raises."""
    import os
    import stat
    real, done = os.fsync, []

    def fsync(descriptor: int) -> None:
        kind = "directory" if stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file"
        done.append(kind)
        if kind == "directory" and fail_on_directory:
            raise OSError(22, "Invalid argument")
        real(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    return done


@pytest.mark.skipif(__import__("os").name == "nt", reason = "Windows can't open a directory: no directory fsync there")
def test_the_file_is_synced_before_it_takes_its_place_and_the_directory_after(tmp_path, monkeypatch):
    done = _recorded_fsyncs(monkeypatch)
    write_json(tmp_path / "x.json", {"a": 1})
    assert done == ["file", "directory"] and read_json(tmp_path / "x.json") == {"a": 1}


@pytest.mark.skipif(__import__("os").name == "nt", reason = "Windows can't open a directory: no directory fsync there")
def test_a_directory_fsync_that_fails_doesnt_undo_the_write(tmp_path, monkeypatch):
    (tmp_path / "x.toml").write_text("old = 1\n")
    done = _recorded_fsyncs(monkeypatch, fail_on_directory = True)
    write_toml(tmp_path / "x.toml", {"a": 1})
    assert done == ["file", "directory"] and read_toml(tmp_path / "x.toml") == {"a": 1} and _temporaries(tmp_path) == []


def test_where_a_directory_can_t_be_opened_only_the_file_is_synced(tmp_path, monkeypatch):
    import os
    monkeypatch.delattr(os, "O_DIRECTORY", raising = False)         # as on Windows
    done = _recorded_fsyncs(monkeypatch)
    write_json(tmp_path / "x.json", {"a": 1})
    assert done == ["file"] and read_json(tmp_path / "x.json") == {"a": 1}


@pytest.mark.skipif(__import__("os").name == "nt", reason = "permission bits are POSIX's")
def test_a_file_that_was_there_keeps_its_mode_and_a_new_one_follows_the_umask(tmp_path):
    import os
    old = tmp_path / "old.json"
    old.write_text("{}")
    old.chmod(0o600)
    write_json(old, {"a": 1})
    assert old.stat().st_mode & 0o777 == 0o600 and read_json(old) == {"a": 1}

    before = os.umask(0o027)
    try:
        write_json(tmp_path / "new.json", {"a": 1})
    finally:
        os.umask(before)
    assert (tmp_path / "new.json").stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(__import__("os").name == "nt", reason = "a symbolic link needs a privilege on Windows")
def test_a_symbolic_link_stays_a_link_and_its_target_is_written(tmp_path):
    (tmp_path / "real").mkdir()
    target = tmp_path / "real" / "app.json"
    target.write_text("{}")
    link = tmp_path / "app.json"
    link.symlink_to(target)
    write_json(link, {"a": 1})
    assert link.is_symlink() and read_json(target) == {"a": 1}
    assert _temporaries(tmp_path) == [] and _temporaries(tmp_path / "real") == []


def test_a_directory_is_refused_before_anything_is_written(tmp_path):
    with pytest.raises(IsADirectoryError, match = "is a directory"):
        write_json(tmp_path, {"a": 1})
    assert list(tmp_path.iterdir()) == []


def test_a_directory_that_isnt_there_is_an_error_and_nothing_is_made(tmp_path):
    with pytest.raises(FileNotFoundError):
        write_json(tmp_path / "missing" / "x.json", {"a": 1})
    assert list(tmp_path.iterdir()) == []


def test_a_key_no_file_can_hold_is_named_by_its_type_and_never_its_text():
    with pytest.raises(TypeError) as caught:
        _plain({(SecretStr("hunter2"), "b"): 1})
    assert "hunter2" not in str(caught.value)
    assert "a list is not a valid key" in str(caught.value)


def test_a_none_in_a_toml_list_names_its_key_and_no_value(tmp_path):
    file = tmp_path / "out.toml"
    with pytest.raises(ValueError) as caught:
        write_toml(file, {"db": {"keys": [SecretStr("hunter2"), None]}})
    assert str(caught.value).startswith("db.keys: TOML has no null")
    assert "hunter2" not in str(caught.value)
    assert not file.exists()


def test_writing_yaml_without_pyyaml_says_what_to_install_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "yaml", None)                  # as if PyYAML were not installed
    with pytest.raises(ModuleNotFoundError, match = r"writing YAML needs PyYAML: pip install cfgcast\[yaml\]"):
        write_yaml(tmp_path / "x.yaml", {"a": 1})
    assert not (tmp_path / "x.yaml").exists()


def test_a_yaml_line_break_of_unicode_is_escaped_not_written_raw():
    pytest.importorskip("yaml")
    from cfgcast._writers import yaml_text
    for text in ("nel\x85here", "line separator", "bom﻿"):
        assert yaml_text({"s": text}).count("\n") == 1 and yaml_text({"s": text}).startswith('s: "')


# ── durations ───────────────────────────────────────────────────────────────

from cfgcast._writers import duration_text                          # noqa: E402


@pytest.mark.parametrize(("value", "text"), [
    (timedelta(0), "0s"),
    (timedelta(hours = 1, minutes = 30), "1h30m"),
    (timedelta(milliseconds = 500), "500ms"),
    (timedelta(days = 1, seconds = 7384), "1d2h3m4s"),
    (timedelta(minutes = -5), "-5m"),
    (timedelta(microseconds = 1), "1us"),
    (timedelta(weeks = 2), "14d"),
    (timedelta.max, "999999999d23h59m59s999ms999us"),
    (timedelta.min, "-999999999d"),
    ], ids = str)
def test_a_duration_is_written_in_the_short_form(value, text):
    assert duration_text(value) == text


@pytest.mark.parametrize("fmt", ["json", "toml", "yaml", "ini"])
def test_a_duration_is_text_in_every_format_and_loads_back(tmp_path, fmt):
    if fmt == "yaml":
        pytest.importorskip("yaml")
    from cfgcast import Config, field, write

    class Job(Config):
        every: timedelta
        retries: list[timedelta] = field(default_factory = list)
        by_name: dict[str, timedelta] = field(default_factory = dict)

    job = Job(every = timedelta(hours = 1, minutes = 30), retries = [timedelta(milliseconds = 500), timedelta(minutes = -5)],
              by_name = {"slow": timedelta(days = 1)})
    write(job, tmp_path / f"job.{fmt}")
    assert "1h30m" in (tmp_path / f"job.{fmt}").read_text()
    assert Job.load(tmp_path / f"job.{fmt}") == job


def test_any_duration_loads_back_exactly():
    import random
    from cfgcast import Config

    class One(Config):
        value: timedelta

    draw = random.Random(7)
    values = [timedelta(microseconds = draw.randint(-10 ** 15, 10 ** 15)) for _ in range(200)]
    for value in [*values, timedelta.max, timedelta.min]:
        assert One.from_dict({"value": duration_text(value)}).value == value, value


def test_to_dict_plain_gives_a_duration_as_its_text():
    from cfgcast import Config, to_dict

    class One(Config):
        value: timedelta = timedelta(seconds = 3)

    assert to_dict(One(), plain = True) == {"value": "3s"} and to_dict(One()) == {"value": timedelta(seconds = 3)}


# ── a None in a dictionary of values (the review of 2026-12-20) ─────────────

def test_a_none_in_a_dictionary_is_refused_by_toml_and_ini_and_nothing_is_written(tmp_path):
    from cfgcast import Config, field, to_text, write

    class Extra(Config):
        extra: dict[str, int | None] = field(default_factory = dict)

    class Nested(Config):
        extra: dict[str, dict[str, int | None]] = field(default_factory = dict)

    for obj, where in ((Extra(extra = {"a": None, "b": 1}), "extra.a"), (Nested(extra = {"x": {"b": 1, "a": None}}), "extra.x.a")):
        for cfg_type in ("toml", "ini"):
            with pytest.raises(ValueError, match = "has no null") as caught:
                to_text(obj, cfg_type)
            assert where in str(caught.value)
            directory = tmp_path / f"{type(obj).__name__}_{cfg_type}"
            directory.mkdir()
            with pytest.raises(ValueError, match = "has no null") as caught:
                write(obj, directory / f"x.{cfg_type}")
            assert where in str(caught.value) and list(directory.iterdir()) == []    # nothing, no temporary file either
        assert type(obj).load(_written(tmp_path, obj, "json")) == obj
        if importlib.util.find_spec("yaml") is not None:
            assert type(obj).load(_written(tmp_path, obj, "yaml")) == obj


def _written(tmp_path: Path, obj: object, suffix: str) -> Path:
    from cfgcast import write

    file = tmp_path / f"{type(obj).__name__}.{suffix}"
    write(obj, file)
    return file


# ── a write that is interrupted after the file is in place ──────────────────

def test_an_interrupt_while_the_directory_is_synced_leaves_the_new_file_whole(tmp_path, monkeypatch):
    import cfgcast._writers
    from cfgcast._writers import _save

    def interrupted(directory: str) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cfgcast._writers, "_sync_directory", interrupted)
    text = "name = 'new'\n" + "x = 1\n" * 1000
    file = tmp_path / "app.toml"
    with pytest.raises(KeyboardInterrupt):
        _save(file, text, new = True)
    assert file.read_text(encoding = "utf-8") == text
    assert [p.name for p in tmp_path.iterdir()] == ["app.toml"]     # no temporary file left either
    with pytest.raises(KeyboardInterrupt):
        _save(file, "replaced\n")                                   # a file that was there: the new text, whole
    assert file.read_text(encoding = "utf-8") == "replaced\n"
