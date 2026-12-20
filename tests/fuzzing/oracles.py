"""
What must hold of any outcome, whatever the input: a load ends in an instance or in one of the errors cfgcast says it
raises (`LOAD_ERRORS`), never another exception; and a secret is in nothing it shows (`shown_texts`, `no_secret_in`):
not in `str`, `repr`, `errors()`, `json()`, a traceback, a pickled error, a warning, `to_text`, `to_dict`.
"""
from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any
import configparser
import json
import linecache
import pickle
import tomllib
import traceback
import warnings

import cfgcast
from cfgcast import ConfigError, ConfigWarning, to_dict, to_text

try:
    import yaml
except ImportError:                                     # without PyYAML no YAML is read: its error can't be met
    _YAML_ERRORS: tuple[type[BaseException], ...] = ()
else:
    _YAML_ERRORS = (yaml.YAMLError,)

#* What a load may raise, as the readers' docstrings say: the ConfigError of the data, the parser's own error of a file
#* that isn't valid in its format (json, tomllib and UnicodeDecodeError are ValueErrors; configparser's and PyYAML's
#* aren't), a ValueError of a top level that isn't a mapping, a clash of ini sections, a variable's text. A plain
#* ValueError or TypeError is one only where cfgcast raises it on purpose (`documented`): not any crash of that type.
LOAD_ERRORS: tuple[type[BaseException], ...] = (ConfigError, ValueError, TypeError, configparser.Error, *_YAML_ERRORS)
#* The parsers' own errors, documented whatever their text and wherever they come from.
_PARSER_ERRORS: tuple[type[BaseException], ...] = (
    json.JSONDecodeError, tomllib.TOMLDecodeError, UnicodeDecodeError, configparser.Error, *_YAML_ERRORS,
    )
#* Where a documented `raise ValueError(...)` / `raise TypeError(...)` is written: cfgcast's own modules.
_PACKAGE = Path(cfgcast.__file__).parent


def documented(error: BaseException) -> bool:
    """
    Whether an error is one cfgcast documents, not a crash: a `ConfigError`, a parser's own error, anything that is no
    plain `ValueError` / `TypeError` (what `allowed` lets in beyond them, an `OSError`), or a plain `ValueError` /
    `TypeError` raised by a `raise` statement of cfgcast's own (its innermost frame: a reader's, a writer's, the
    load's). A `None + 1` in `_build` is a TypeError, and not documented; nor is one a plugin or a library raises.
    """
    if isinstance(error, (ConfigError, *_PARSER_ERRORS)) or type(error) not in (ValueError, TypeError):
        return True
    innermost = error.__traceback__
    if innermost is None:
        return False
    while innermost.tb_next is not None:
        innermost = innermost.tb_next
    file = innermost.tb_frame.f_code.co_filename
    return Path(file).parent == _PACKAGE and linecache.getline(file, innermost.tb_lineno).lstrip().startswith("raise ")


@dataclass
class Outcome:
    """What a call gave: its value, or the exception it raised, and the warnings it issued."""
    value: Any = None
    error: BaseException | None = None
    warned: list[warnings.WarningMessage] | None = None

    @property
    def problems(self) -> list[dict[str, Any]]:
        return self.error.errors() if isinstance(self.error, ConfigError) else []


def outcome(call: Callable[[], Any], allowed: tuple[type[BaseException], ...] = LOAD_ERRORS) -> Outcome:
    """
    Run `call`, its warnings caught. An exception it may raise (`allowed`, and `documented`) is the outcome; any
    other goes through, and fails the test with its traceback.
    """
    with warnings.catch_warnings(record = True) as warned:
        warnings.simplefilter("always")
        try:
            return Outcome(call(), None, list(warned))
        except allowed as error:
            if not documented(error):
                raise
            return Outcome(None, error, list(warned))


def same_outcome(first: Outcome, second: Outcome) -> bool:
    """Two outcomes are the same: equal values, or errors of one type with the same text and the same `errors()`."""
    if (first.error is None) != (second.error is None):
        return False
    if first.error is None:
        return bool(first.value == second.value)
    assert second.error is not None
    return (
        type(first.error) is type(second.error)
        and str(first.error) == str(second.error)
        and first.problems == second.problems
        and [str(each.message) for each in first.warned or []] == [str(each.message) for each in second.warned or []]
        )


# ── secrets ─────────────────────────────────────────────────────────────────

def forms_of(secret: str) -> set[str]:
    """
    The ways a text can be shown: as it is, as `repr` and `ascii` write it, as JSON writes it, as a pickle may hold
    it. A secret shown in any of them is shown.
    """
    found = {secret, repr(secret)[1:-1], ascii(secret)[1:-1], json.dumps(secret)[1:-1],
             json.dumps(secret, ensure_ascii = False)[1:-1], secret.encode("unicode_escape").decode("ascii")}
    return {form for form in found if form}


def _chain(error: BaseException) -> list[BaseException]:
    """An exception and every one its `__cause__` / `__context__` leads to (each once)."""
    found: list[BaseException] = []
    waiting = [error]
    while waiting:
        each = waiting.pop()
        if any(each is seen for seen in found):
            continue
        found.append(each)
        waiting += [linked for linked in (each.__cause__, each.__context__) if linked is not None]
    return found


def _public_vars(error: BaseException) -> list[str]:
    """
    The `repr` of each public attribute of an exception (`vars`). A private one (`_pending`: enforced's lazy problems,
    the raw arguments until `problems` is read) is no more a way of showing than a traceback's frame locals, and is left out.
    """
    return [f"{name} = {value!r}" for name, value in vars(error).items() if not name.startswith("_")]


def shown_texts(thing: Any) -> list[str]:
    """
    Every text a thing shows: of an exception its `str`, `repr`, traceback (its cause and context too), `errors()`,
    `json()`, `message`, its public attributes (`vars`, not those starting with `_`, not its frames), the same of each
    exception of its cause / context chain, and of it pickled: the pickle's bytes as text, and `str`, `repr`, `errors()`
    of it unpickled; of a warning its `str`, `shown()`, `errors()`; of a configuration its `repr`, `str`, `to_text` in
    every format and `to_dict(plain = True)`.
    """
    texts: list[str] = []
    if isinstance(thing, warnings.WarningMessage):
        thing = thing.message
    if isinstance(thing, BaseException):
        texts.append("".join(traceback.format_exception(thing)))
        for each in _chain(thing):
            texts += [str(each), repr(each), *_public_vars(each)]
            if isinstance(each, (ConfigError, ConfigWarning)):
                texts += [repr(each.errors()), json.dumps(each.errors(), default = repr)]
                if isinstance(each, ConfigError):
                    texts += [each.json(), each.message]
                else:
                    texts.append(each.shown())
        try:
            dumped = pickle.dumps(thing)
        except Exception as error:                      # an error that doesn't pickle is a finding of its own
            raise AssertionError(f"{type(thing).__name__} doesn't pickle: {error!r}") from error
        texts += [dumped.decode("latin-1"), dumped.decode("utf-8", "replace")]
        back = pickle.loads(dumped)
        texts += [str(back), repr(back)]
        if isinstance(back, ConfigError):
            texts.append(repr(back.errors()))
    elif is_dataclass(thing) and not isinstance(thing, type):
        texts += [repr(thing), str(thing)]
        for cfg_type in ("json", "toml", "ini", "yaml"):
            try:
                texts.append(to_text(thing, cfg_type))
            except (ValueError, TypeError, ModuleNotFoundError) as error:
                texts.append(str(error))
        texts.append(json.dumps(to_dict(thing, plain = True)))
        texts += [repr(getattr(thing, each.name)) for each in fields(thing)]
    else:
        texts.append(str(thing))
    return texts


def no_secret_in(things: Iterable[Any], secrets: Iterable[str]) -> None:
    """An `AssertionError` that says where, if a secret (in any of its forms) is in a text any of `things` shows."""
    secrets = list(secrets)
    for thing in things:
        for text in shown_texts(thing):
            for secret in secrets:
                for form in forms_of(secret):
                    assert form not in text, f"the secret {secret!r} is shown (as {form!r}) by {type(thing).__name__}:\n{text}"
    return


def outcome_things(result: Outcome) -> list[Any]:
    """What an outcome shows: its value or its error, and its warnings."""
    return [thing for thing in (result.value, result.error) if thing is not None] + list(result.warned or [])
