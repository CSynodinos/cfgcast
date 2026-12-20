"""
The classes the fuzz tests use: enums a field may hold, hand-written configurations with a secret, and the registry of
generated ones. A generated class is made by `make_class` (with `types.new_class`, its annotations as objects, never
text: the same on 3.13, which evaluates them at once, and on 3.14, which defers them), named `Generated<n>` in this
module, and found here by name as long as it lives (`__getattr__`, a weak registry), so a `ConfigError` that names it
pickles. Only pickle finds it so: enforced asks too (`_lifetime.findable`), and keeps a class its module holds in its
annotation caches (such a class lives as long as the module), so an answer to enforced kept the classes of old examples
for good (4,096 of them, 150 MB, in a deep run). Unknown to enforced, a generated class is one made at run time, and it
goes when nothing holds it (`test_soak` checks it).
"""
from collections.abc import Iterator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Any
import atexit
import itertools
import os
import shutil
import sys
import tempfile
import threading
import types
import weakref

from enforced.data_types import SecretStr

from cfgcast import Config, field


class Colour(Enum):
    """An enum of text values."""
    RED = "red"
    GREEN = "green"
    BLUE_GREEN = "blue-green"


class Level(Enum):
    """An enum of whole numbers: text from ini or a variable must find it by its value."""
    LOW = 1
    HIGH = 2


#* The classes made by make_class, by name, for as long as something holds them (an instance, an error). Nothing else
#* here refers to them.
_MADE: "weakref.WeakValueDictionary[str, type]" = weakref.WeakValueDictionary()
_COUNT = itertools.count()
_LOCK = threading.Lock()


def __getattr__(name: str) -> Any:
    """
    A generated class by its name, for pickle; not for enforced. Not a metaclass with a `copyreg` reducer instead:
    enforced keeps a class with a metaclass in its annotation caches too (`_container._UNPACKED`).
    """
    caller = sys._getframe(1)
    if name in _MADE and not str(caller.f_globals.get("__name__", "")).startswith("enforced"):
        try:
            return _MADE[name]
        except KeyError:                                            # gone meanwhile
            pass
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def make_class(
    annotations: dict[str, Any],
    defaults: dict[str, Any],
    base: type = Config,
    options: dict[str, Any] | None = None,
    namespace: dict[str, Any] | None = None,
    ) -> type:
    """
    A configuration class, as a class statement would make it: `annotations` (name -> annotation object), `defaults`
    (name -> a default or a `field(...)`), below `base`, with `options` as its class keywords and `namespace` added to
    its body (a `__post_init__`). Registered by its name, `Generated<n>` (weakly: see the module's docstring).
    """
    with _LOCK:
        name = f"Generated{next(_COUNT)}"

    def body(space: dict[str, Any]) -> None:
        space["__annotations__"] = dict(annotations)
        space["__module__"] = __name__
        space["__qualname__"] = name
        space.update(defaults)
        space.update(namespace or {})

    made = types.new_class(name, (base,), dict(options or {}), body)
    _MADE[name] = made
    return made


#* The marker of a generated secret's long form: text that no message, key or file name of cfgcast holds.
SECRET_MARK = "S3cr3t"


class Database(Config):
    """A section with a secret."""
    host: str
    password: SecretStr
    port: int = 5432


class Vault(Config, frozen = False):
    """
    A configuration with secrets in every shape a field may hold one, and a value that is no secret: what the secrets
    fuzz test loads from every source. Not frozen, so an assignment is tried too.
    """
    name: str
    token: SecretStr
    tokens: list[SecretStr] = field(default_factory = list)
    count: int = 0
    by_name: dict[str, SecretStr] = field(default_factory = dict)


class Lenient(Config, strict = False):
    """Unknown keys are ignored (a `ConfigWarning` names them): a secret as the value of one must not be shown."""
    name: str
    token: SecretStr


class Checked(Config):
    """
    A `__post_init__` that raises with the secret in its text: the message must leave the text out, and the
    exception must not be the error's cause.
    """
    token: SecretStr
    db: Database
    count: int = 0

    def __post_init__(self) -> None:
        if self.count < 0:
            raise ValueError(f"count is below zero for token {self.token.get_secret_value()}!")
        if self.count == 1:
            raise ValueError(f"the database password {self.db.password.get_secret_value()!s} is refused")
        return


class Frozen(Config):
    """A frozen configuration with a secret: an assignment is a `FrozenConfigError`, which must not show the value."""
    token: SecretStr
    db: Database


# ── the file system ─────────────────────────────────────────────────────────

_ROOT: list[str] = []


@contextmanager
def scratch() -> Iterator[Path]:
    """
    A new empty directory for one example, removed after it. Not pytest's `tmp_path`: a function's fixture is made once
    for all the examples of a Hypothesis test.
    """
    if not _ROOT:
        _ROOT.append(tempfile.mkdtemp(prefix = "cfgcast-fuzz-"))
        atexit.register(shutil.rmtree, _ROOT[0], True)
    folder = tempfile.mkdtemp(dir = _ROOT[0])
    try:
        yield Path(folder)
    finally:
        shutil.rmtree(folder, ignore_errors = True)


def write_bytes(path: Path, data: bytes) -> Path:
    """`data` as the whole of `path`; the path."""
    with open(path, "wb") as stream:
        stream.write(data)
    return path


def is_windows() -> bool:
    return os.name == "nt"
