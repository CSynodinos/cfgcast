"""
Many loads, writes, templates, failures and warnings in one process leave nothing behind: no object kept (the garbage
collector's count) and no memory kept (`tracemalloc`; not on a free-threaded build, whose allocator gives freed memory
back later), `_sources._LOADED` no fuller once the instances go, no open file (`/proc/self/fd`, on Linux), no temporary
file beside one written, no thread, no `warnings` filter added. Every round has inputs of its own (names, tags, a key,
the file's text), so a cache keyed by an input grows with the rounds and is caught.

The measured rounds come in four windows after a warm-up (traced from before it: memory allocated before tracing and
freed later, 3.13's one-time ~1.9 MB table resize, is no growth); a check fails only when two windows in a row grow past
its limit (20 objects, 512 bytes), so a one-time growth is not a leak, and a leak, which grows in every window, is.
Python's type cache is emptied before each count (it keeps the last 4,096 names it was asked for, which new text in
every round fills slowly). The default budget (`--soak`, 300 rounds: windows of 75) catches an object kept every
round or two, and some 10 bytes a round or more (a list slot per load, a cache of each file's text, a string per
template); `--soak 1000` a few bytes a round. `pytest -m soak --soak 5000` goes hard.

Classes made at run time go too (new configuration classes every round, loaded, refused, written, templated; generated
ones, their errors pickled): nothing in cfgcast or enforced keeps one. Writers at the same time leave a file whole (one writer's
text, never a mixture), and loads at the same time agree.
"""
from dataclasses import replace
from pathlib import Path
from typing import Any
import gc
import os
import pickle
import sys
import sysconfig
import threading
import tracemalloc
import warnings
import weakref

import pytest

from enforced.data_types import SecretStr

import cfgcast._sources
from cfgcast import (
    Config,
    ConfigError,
    ConfigWarning,
    FrozenConfigError,
    field,
    sources_of,
    template_text,
    to_dict,
    to_text,
    write,
    write_template,
    )

from fuzzing.apps import make_class

try:
    import yaml  # noqa: F401
    FORMATS = ["json", "toml", "ini", "yaml"]
except ImportError:
    FORMATS = ["json", "toml", "ini"]


class Database(Config):
    host: str
    port: int = 5432
    password: SecretStr = SecretStr("")


class App(Config):
    name: str
    debug: bool = False
    tags: list[str] = field(default_factory = list)
    db: Database


class Loose(Config, strict = False):
    name: str


def _open_files() -> set[str]:
    """What this process has open (Linux): each descriptor and what it points at; empty where it can't be told."""
    if not sys.platform.startswith("linux"):
        return set()
    found: set[str] = set()
    for descriptor in os.listdir("/proc/self/fd"):
        try:
            found.add(f"{descriptor} -> {os.readlink(f'/proc/self/fd/{descriptor}')}")
        except OSError:
            pass                                                    # closed while listed (the listing's own)
    return found


def _round(folder: Path, number: int) -> None:
    """One round of everything a program does with cfgcast, good and bad, its inputs this round's own; nothing of it kept."""
    cfg_type = FORMATS[number % len(FORMATS)]
    file = folder / f"app.{cfg_type}"
    app = App(name = f"app{number}", tags = [f"t{number}", "b"],
              db = Database(host = f"h{number}", password = SecretStr(f"pw{number}")))
    write(app, file)
    port = str(number % 65536)
    loaded = App.load(file, env_prefix = "APP_", env = {"APP_DEBUG": "true", "APP_DB__PORT": port})
    assert loaded.db.port == number % 65536 and sources_of(loaded)["db.port"] == "APP_DB__PORT"
    assert App.load(file, overrides = {"db": {"host": f"other{number}"}}).db.host == f"other{number}"
    to_text(loaded, cfg_type)
    to_dict(loaded, plain = True)
    with pytest.raises(ConfigError):
        App.from_dict({"name": number, "db": {"port": f"x{number}"}, f"unknown{number}": 1})
    with pytest.raises(ConfigError):
        App.load(file, overrides = {"db": {"port": f"not a port {number}"}})
    with pytest.raises(FrozenConfigError):
        loaded.name = f"changed{number}"                             # type: ignore[misc]
    with pytest.raises(ValueError):
        write(replace(app, tags = [f"a,{number}"]), folder / "refused.ini")     # an ini list item with a comma: refused up front
    with warnings.catch_warnings(record = True) as caught:
        warnings.simplefilter("always")
        Loose.from_dict({"name": f"x{number}", f"extra{number}": 1})
    assert [type(each.message) for each in caught] == [ConfigWarning]
    if cfg_type != "json":
        write_template(App, folder / f"template.{cfg_type}", overwrite = True)
        template_text(App, cfg_type)
    return


#* Not what a coverage run's tracer keeps, nor tracemalloc's own, nor what this test allocates (3.14t: the free-threaded
#* collector's bookkeeping, tens of KB either way): cfgcast's.
_NOT_OURS = [
    tracemalloc.Filter(False, f"*{os.sep}coverage{os.sep}*", all_frames = True),
    tracemalloc.Filter(False, tracemalloc.__file__),
    tracemalloc.Filter(False, __file__),
    ]


def _kept() -> tuple[int, int, dict[str, int]]:
    """
    After a collection: the objects alive, the bytes traced (not this test's), and where they are (place -> bytes: text,
    which the collector doesn't count, so what a window keeps of its own is one dictionary).
    """
    #* Python's own type cache (4,096 entries) holds the names it was last asked for: new text in every round fills it
    #* slowly, a few KB that look like a leak for a thousand rounds.
    getattr(sys, "_clear_internal_caches", getattr(sys, "_clear_type_cache", lambda: None))()
    gc.collect()
    objects = len(gc.get_objects())                                 # before the snapshot: its traces are objects too
    snapshot = tracemalloc.take_snapshot().filter_traces(_NOT_OURS)
    #* Where, as file:line of the frames: not `format()`, which reads the source lines into `linecache` (megabytes).
    where = {"\n".join(f"  {frame.filename}:{frame.lineno}" for frame in stat.traceback): stat.size
             for stat in snapshot.statistics("traceback")}
    del snapshot
    return objects, sum(where.values()), where


def _grew_twice(growth: list[int], limit: int) -> bool:
    """Whether two windows in a row grew past `limit`: a leak grows in every window, a one-time growth in one."""
    return any(first > limit and second > limit for first, second in zip(growth, growth[1:]))


def _most(before: dict[str, int], after: dict[str, int]) -> str:
    """The five places that grew the most between two windows, for a failure's message."""
    grown = sorted(((size - before.get(place, 0), place) for place, size in after.items()), reverse = True)[:5]
    return "\n".join(f"{size} B:\n{place}" for size, place in grown)


@pytest.mark.soak
@pytest.mark.filterwarnings("error::ResourceWarning", "error::pytest.PytestUnraisableExceptionWarning")
def test_many_rounds_leave_nothing_behind(tmp_path: Path, soak_rounds: int, monkeypatch: pytest.MonkeyPatch) -> None:
    #* Traced from before the warm-up: what was allocated before tracing and freed later (a table resized) is no growth.
    tracemalloc.start(6)
    try:
        for number in range(-100, 0):                               # warmed up: modules loaded, caches full
            _round(tmp_path, number)
        gc.collect()
        loaded_before = len(cfgcast._sources._LOADED)
        threads, files, filters = set(threading.enumerate()), _open_files(), list(warnings.filters)
        #* A filter added on every call: the warm-up added it first, and `filterwarnings` takes out the same one before
        #* it puts it in again, so the list is the same after. Every call is counted (this test's own aren't).
        added: list[str] = []
        for name in ("filterwarnings", "simplefilter"):
            def counted(*args: object, _original: Any = getattr(warnings, name), **kwargs: object) -> None:
                if sys._getframe(1).f_globals.get("__name__") != __name__:
                    added.append(f"{args} {kwargs}")
                _original(*args, **kwargs)
            monkeypatch.setattr(warnings, name, counted)
        windows = 4
        size = max(soak_rounds // windows, len(FORMATS))
        objects: list[int] = []
        traced: list[int] = []
        stats: list[dict[str, int]] = []
        for window in range(windows + 1):
            if window:
                for number in range((window - 1) * size, window * size):    # new inputs in every round
                    _round(tmp_path, number)
            alive, nbytes, where = _kept()
            objects.append(alive)
            traced.append(nbytes)
            stats.append(where)
    finally:
        tracemalloc.stop()
    monkeypatch.undo()
    object_growth = [after - before for before, after in zip(objects, objects[1:])]
    byte_growth = [after - before for before, after in zip(traced, traced[1:])]
    #* A dozen objects in the first window (tracemalloc's own), none after it. One kept every round or two is 40 to 75
    #* a window at the default budget; a few bytes a round are some hundreds.
    assert not _grew_twice(object_growth, 20), f"objects kept, window by window of {size} rounds: {object_growth}"
    if not sysconfig.get_config_var("Py_GIL_DISABLED"):
        worst = max(range(1, windows), key = lambda index: min(byte_growth[index - 1], byte_growth[index]))
        assert not _grew_twice(byte_growth, 512), (
            f"bytes kept, window by window of {size} rounds: {byte_growth}; the most:\n" + _most(stats[worst], stats[worst + 1]))
    assert len(cfgcast._sources._LOADED) <= loaded_before, "sources_of keeps instances that are gone"
    assert set(threading.enumerate()) == threads
    assert _open_files() - files == set()
    assert added == [], "a warnings filter was added while measured"
    assert sorted(map(repr, warnings.filters)) == sorted(map(repr, filters))
    assert not [each for each in warnings.filters if "cfgcast" in repr(each) or isinstance(each[2], type) and issubclass(each[2], ConfigWarning)]
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [f"app.{cfg_type}" for cfg_type in FORMATS] + [f"template.{cfg_type}" for cfg_type in FORMATS if cfg_type != "json"]
        ), "a temporary file was left beside one written"


def _made(folder: Path, number: int) -> list[weakref.ref[type]]:
    """
    A round with configuration classes of its own, as a program that makes them at run time (a plugin's, a test's):
    loaded, refused (also by its `__post_init__`), written, templated; and generated ones (`fuzzing.apps`), their error pickled. Weak
    references to the classes made.
    """
    class Section(Config):
        host: str
        password: SecretStr = SecretStr("")
        ports: list[int] = field(default_factory = list)

    class Made(Config, keys = "kebab-case"):
        name: str
        by_region: dict[str, Section] = field(default_factory = dict)
        servers: list[Section] = field(default_factory = list)
        db: Section

        def __post_init__(self) -> None:
            if self.name == "refused":
                raise ValueError("refused by its own check")

    formats = [cfg_type for cfg_type in FORMATS if cfg_type != "ini"]  # ini holds no list of sections
    cfg_type = formats[number % len(formats)]
    file = folder / f"made.{cfg_type}"
    made = Made(name = f"m{number}", by_region = {"eu": Section(host = "e")}, servers = [Section(host = "s", ports = [number])],
                db = Section(host = f"h{number}", password = SecretStr(f"pw{number}")))
    write(made, file)
    assert Made.load(file, env_prefix = "MADE_", env = {"MADE_NAME": f"m{number}"}) == made
    with pytest.raises(ConfigError):
        Made.from_dict({"name": "refused", "db": {"host": 1, "ports": "x"}, "servers": [{}], f"extra{number}": 1})
    with pytest.raises(ConfigError):
        Made.from_dict({"name": "refused", "db": {"host": "h"}})          # its __post_init__
    to_text(Made.load(file), cfg_type)
    if cfg_type != "json":
        template_text(Made, cfg_type)
    inner: Any = make_class({"port": int, "token": SecretStr}, {"port": 1})
    outer: Any = make_class({"name": str, "db": inner, "servers": list[inner]}, {}, options = {"strict": False})
    with pytest.raises(ConfigError) as caught:
        outer.from_dict({"name": number, "db": {"port": "x", "token": "t"}, "servers": [{"token": "u"}]})
    assert pickle.loads(pickle.dumps(caught.value)).schema is outer
    return [weakref.ref(cls) for cls in (Section, Made, inner, outer)]


@pytest.mark.soak
def test_classes_made_at_run_time_go(tmp_path: Path, soak_rounds: int) -> None:
    """
    A configuration class goes once nothing holds it: neither cfgcast nor enforced keeps it (nor the registry of the fuzz
    tests' generated classes). enforced's caches are bounded (4,096 annotations each), so they don't keep the classes
    either way, and are not measured here.
    """
    rounds = max(soak_rounds // 4, 20)
    kept: list[weakref.ref[type]] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConfigWarning)
        for number in range(rounds):
            kept.extend(_made(tmp_path, number))
    gc.collect()
    alive = [ref().__qualname__ for ref in kept if ref() is not None]     # type: ignore[union-attr]
    assert alive == [], f"{len(alive)} of {len(kept)} classes made at run time are kept alive: {alive[:8]}"


@pytest.mark.soak
def test_writers_at_the_same_time_leave_the_file_whole(tmp_path: Path, soak_rounds: int) -> None:
    file = tmp_path / "app.json"
    writers = 6
    versions = [App(name = f"writer{number}" * 50, tags = [str(number)] * 200, db = Database(host = f"h{number}")) for number in range(writers)]
    texts = {to_text(version, "json", reveal_secrets = True) for version in versions}
    write(versions[0], file)
    rounds = max(soak_rounds // writers, 20)
    errors: list[BaseException] = []
    seen: list[str] = []
    start = threading.Barrier(writers + 1)
    done = threading.Event()

    def writer(version: App) -> None:
        try:
            start.wait()
            for _ in range(rounds):
                try:
                    write(version, file)
                except PermissionError:
                    if os.name != "nt":                             # Windows: the file is open in the reader a moment
                        raise
        except BaseException as error:                              # reported by the test, never lost in a thread
            errors.append(error)

    def reader() -> None:
        try:
            start.wait()
            while not done.is_set():
                try:
                    seen.append(file.read_text(encoding = "utf-8"))
                    App.load(file)
                except PermissionError:
                    if os.name != "nt":
                        raise
        except BaseException as error:
            errors.append(error)

    workers = [threading.Thread(target = writer, args = (version,)) for version in versions]
    watcher = threading.Thread(target = reader)
    for worker in [*workers, watcher]:
        worker.start()
    for worker in workers:
        worker.join(timeout = 300)
    done.set()
    watcher.join(timeout = 60)
    assert not any(worker.is_alive() for worker in [*workers, watcher]), "a thread is stuck"
    assert errors == []
    assert file.read_text(encoding = "utf-8") in texts
    assert all(text in texts for text in seen), "a reader saw a file half written"
    assert [path.name for path in tmp_path.iterdir()] == ["app.json"], "a temporary file was left"


@pytest.mark.soak
def test_loads_at_the_same_time_agree(tmp_path: Path, soak_rounds: int) -> None:
    file = tmp_path / "app.toml"
    write(App(name = "app", tags = ["a"], db = Database(host = "h", port = 1)), file)
    expected = App.load(file, env_prefix = "APP_", env = {"APP_DB__PORT": "9"})
    expected_sources = sources_of(expected)
    with pytest.raises(ConfigError) as wrong:
        App.from_dict({"name": 1, "db": {"port": "x"}})
    expected_problems = wrong.value.errors()
    threads = 8
    rounds = max(soak_rounds // threads, 20)
    errors: list[BaseException] = []
    start = threading.Barrier(threads)

    def load() -> None:
        try:
            start.wait()
            for _ in range(rounds):
                got = App.load(file, env_prefix = "APP_", env = {"APP_DB__PORT": "9"})
                assert got == expected and sources_of(got) == expected_sources
                with pytest.raises(ConfigError) as caught:
                    App.from_dict({"name": 1, "db": {"port": "x"}})
                assert caught.value.errors() == expected_problems
        except BaseException as error:
            errors.append(error)

    workers = [threading.Thread(target = load) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout = 300)
    assert not any(worker.is_alive() for worker in workers), "a thread is stuck"
    assert errors == []
