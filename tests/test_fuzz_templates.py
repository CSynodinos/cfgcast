"""
A template is a file to fill in: with every `#key` line put back (the `#` taken off; a `# note` stays a note), it loads,
or fails only because a key is missing below the one commented item of a list or dictionary of sections (that item may
not be enough), and every key with a default (not None, not a secret: those are commented out) loads back as that
default, exactly (`fuzzing.exact`), unless the template comments it out (a default the format can't hold). `write_template`
writes `template_text`. And a template never holds a secret's value, whatever default holds it.

The cases the fuzz test found are kept below: the placeholder of a date, a datetime, a time, a `Decimal` (it was `""`),
in ini the placeholder of a dictionary (it was `x =`, text), in YAML an empty dictionary (it was null, `x:`), and in YAML
the item of a list of sections that have no keys (it was a bare `-`).
"""
import pytest

pytest.importorskip("hypothesis")

from dataclasses import MISSING, fields
from pathlib import Path
from typing import Any
import re

from hypothesis import assume, given, strategies as st
from enforced.data_types import SecretStr

from cfgcast import ConfigError, field, template_text, write_template
from fuzzing.apps import make_class, scratch
from fuzzing.exact import holds
from fuzzing.oracles import forms_of, outcome
from fuzzing.secrets_kinds import SECRETS
from fuzzing.strategies import Schema, schemas

try:
    import yaml  # noqa: F401
    FORMATS = ["toml", "ini", "yaml"]
except ImportError:
    FORMATS = ["toml", "ini"]

#* A `#` with no space after it is a key to put back (the template's own rule); `# ` is a note.
_COMMENTED = re.compile(r"(?m)^(\s*)#(?=[^\s#])")


def uncommented(text: str) -> str:
    """The template with every key put back."""
    return _COMMENTED.sub(r"\1", text)


def _may_be_missing(schema: Schema, path: tuple[Any, ...], cfg_type: str) -> bool:
    """
    Whether a key path goes into an item of a list or dictionary of sections (the template's one example of it), or,
    in ini, is a list of sections (the template says in a note that ini can't hold one).
    """
    for index, part in enumerate(path):
        spec = next((spec for spec in schema.fields if spec.key == part), None)
        if spec is None:
            return False
        kind = spec.kind.inner if spec.kind.shape == "optional" and spec.kind.inner is not None else spec.kind
        if kind.shape == "sections":
            return len(path) > index + 2 or (cfg_type == "ini" and kind.how in ("list", "tuple") and len(path) == index + 1)
        if kind.shape != "section" or kind.schema is None:
            return False
        schema = kind.schema
    return False


def _commented(text: str) -> set[str]:
    """
    The keys a template writes behind a `#` (bare or quoted): a default the format can't hold is one (the template
    says so in a note), and with the `#` taken off it is the placeholder. By key alone, at any depth: lenient.
    """
    found = set()
    for line in text.splitlines():
        match = re.match(r"\s*#(?=[^\s#])(.*)", line)
        if match:
            rest = match.group(1).lstrip("[").lstrip("- ")
            found.add(re.split(r"\s*[=:\]]", rest, maxsplit = 1)[0].strip().strip("\"'"))
    return found


def _defaults_differ(value: Any, schema: Schema, commented: set[str], path: str = "") -> str | None:
    """
    What isn't its default, of every field with one that the template writes as it is (not None, not a secret, not
    commented out), at any depth.
    """
    for spec in schema.fields:
        here, kind, got = f"{path}{spec.key}", spec.kind, getattr(value, spec.name)
        #* A list or dictionary of sections is written as one example item, whatever its default: not judged here.
        if (spec.default is not MISSING and spec.default is not None and not kind.secret and kind.shape != "sections"
                and spec.key not in commented):
            differs = holds(got, spec.default, kind)
            if differs is not None:
                return f"{here}: {differs}"
        below = kind.inner if kind.shape == "optional" and kind.inner is not None and kind.inner.shape == "section" else kind
        if below.shape == "section" and below.schema is not None and got is not None:
            found = _defaults_differ(got, below.schema, commented, f"{here}.")
        elif below.shape == "sections" and below.schema is not None:
            items = got.items() if isinstance(got, dict) else enumerate(got)
            found = next((differs for key, item in items if (differs := _defaults_differ(item, below.schema, commented, f"{here}[{key!r}]."))), None)
        else:
            found = None
        if found is not None:
            return found
    return None


@pytest.mark.fuzz
@given(st.data(), st.sampled_from(FORMATS))
def test_a_template_with_its_keys_put_back_loads(data: st.DataObject, cfg_type: str) -> None:
    schema = data.draw(schemas(), label = "schema")
    text = outcome(lambda: template_text(schema.cls, cfg_type), (ValueError, TypeError))
    with scratch() as folder:
        file = folder / f"template.{cfg_type}"
        written = outcome(lambda: write_template(schema.cls, file), (ValueError, TypeError))
        if text.error is not None:
            #* Refused (ini can't hold a list of sections): the same refusal, and no file.
            assert type(written.error) is type(text.error) and str(written.error) == str(text.error)
            assert not file.exists()
            return
        assert written.error is None, written.error
        assert file.read_text(encoding = "utf-8") == text.value
        filled = folder / f"filled.{cfg_type}"
        filled.write_text(uncommented(text.value), encoding = "utf-8")
        result = outcome(lambda: schema.cls.load(filled))
        shown = uncommented(text.value)
        if result.error is not None:
            assert isinstance(result.error, ConfigError), f"{result.error!r}\n{shown}"
            for problem in result.problems:
                #* Only a key missing inside the one example item of a list or dictionary of sections (or ini's list of them).
                assert problem["type"] == "missing" and _may_be_missing(schema, tuple(problem["loc"][1:]), cfg_type), f"{result.problems}\n{shown}"
            return
        assert (differs := _defaults_differ(result.value, schema, _commented(text.value))) is None, f"{differs}\n{shown}"


@pytest.mark.fuzz
@given(st.lists(SECRETS, min_size = 4, max_size = 4, unique = True), st.sampled_from(FORMATS))
def test_a_template_never_holds_a_secret(secrets: list[str], cfg_type: str) -> None:
    first, second, third, fourth = secrets
    inner = make_class({"password": SecretStr, "host": str}, {"password": field(default = SecretStr(third)), "host": "h"})
    schema = make_class(
        {"token": SecretStr, "maybe": SecretStr | None, "tokens": list[SecretStr], "db": inner, "named": dict[str, SecretStr]},
        {
            "token": first,
            "maybe": field(default = SecretStr(second)),
            "tokens": field(default_factory = lambda: [SecretStr(fourth)]),
            "named": field(default_factory = lambda: {"k": SecretStr(first)}),
            },
        )
    result = outcome(lambda: template_text(schema, cfg_type), (ValueError, TypeError))
    shown = str(result.error) if result.error is not None else result.value
    for secret in secrets:
        for form in forms_of(secret):
            assert form not in shown, f"{secret!r} in the template:\n{shown}"


# ── found by the fuzz test, kept ────────────────────────────────────────────

@pytest.mark.parametrize("cfg_type", FORMATS)
@pytest.mark.parametrize("annotation", ["date", "datetime", "time", "Decimal", "UUID", "date | None", "list[date]", "dict[str, date]"])
def test_a_date_s_placeholder_loads(tmp_path: Path, cfg_type: str, annotation: str) -> None:
    """The placeholder of a required date, datetime, time, `Decimal`, `UUID` was `""` (`#day = ""`), which doesn't load once the '#' is taken off."""
    from datetime import date, datetime, time
    from decimal import Decimal
    from uuid import UUID

    hint = {
        "date": date, "datetime": datetime, "time": time, "Decimal": Decimal, "UUID": UUID, "date | None": date | None,
        "list[date]": list[date], "dict[str, date]": dict[str, date],
        }[annotation]
    schema = make_class({"day": hint}, {})
    file = tmp_path / f"filled.{cfg_type}"
    file.write_text(uncommented(template_text(schema, cfg_type)), encoding = "utf-8")
    schema.load(file)


def test_a_dictionary_s_placeholder_loads_in_ini(tmp_path: Path) -> None:
    """ini: the placeholder of a required dict[str, X] was `#names =` (text, not a dictionary); it is a section, `#[names]`."""
    inner = make_class({"names": dict[str, int]}, {})
    schema = make_class({"names": dict[str, int], "db": inner, "servers": dict[str, inner]}, {})
    text = template_text(schema, "ini")
    assert "#[names]" in text and "#[db.names]" in text and "#[servers.name.names]" in text
    file = tmp_path / "filled.ini"
    file.write_text(uncommented(text), encoding = "utf-8")
    loaded = schema.load(file)
    assert loaded.names == {} and loaded.db.names == {} and loaded.servers["name"].names == {}


def test_an_empty_dictionary_default_loads_from_a_yaml_template(tmp_path: Path) -> None:
    """YAML: an empty dictionary default was written `names:` (null, which is an empty section only); it is `names: {}`."""
    pytest.importorskip("yaml")
    schema = make_class(
        {"names": dict[str, str], "nested": dict[str, dict[str, int]], "required": dict[str, int]},
        {"names": field(default_factory = dict), "nested": field(default_factory = lambda: {"a": {}})},
        )
    text = template_text(schema, "yaml")
    assert "\nnames: {}\n" in text and "  a: {}\n" in text and "\n#required: {}\n" in text
    file = tmp_path / "template.yaml"
    file.write_text(text, encoding = "utf-8")
    with pytest.raises(ConfigError) as error:                       # as written: only the required key is missing
        schema.load(file)
    assert [(problem["type"], tuple(problem["loc"][1:])) for problem in error.value.errors()] == [("missing", ("required",))]
    file.write_text(uncommented(text), encoding = "utf-8")
    assert schema.load(file) == schema(required = {})


def test_a_list_of_empty_sections_loads_from_a_yaml_template(tmp_path: Path) -> None:
    """YAML: the one item of a list (or dictionary) of sections with no keys was a bare `-` (a null item, refused); it is `- {}`."""
    pytest.importorskip("yaml")
    empty = make_class({}, {})
    schema = make_class({"servers": list[empty], "by_name": dict[str, empty]}, {})
    text = template_text(schema, "yaml")
    assert "  #- {}\n" in text and "  #name: {}\n" in text
    file = tmp_path / "filled.yaml"
    file.write_text(uncommented(text), encoding = "utf-8")
    loaded = schema.load(file)
    assert loaded.servers == [empty()] and loaded.by_name == {"name": empty()}


@pytest.mark.parametrize("cfg_type", [kind for kind in FORMATS if kind != "ini"])
def test_a_doc_with_a_control_character_loads(tmp_path: Path, cfg_type: str) -> None:
    """
    Found by the fuzz test: `field(doc = "x\\x08")` is written as `# x\\x08`; TOML refuses a control character in a
    comment (`TOMLDecodeError`), YAML any character that isn't printable (`ReaderError`), so the template doesn't load
    even as written. ini reads it. Fixed: a character that isn't printable is escaped in the comment (`# x\\x08`).
    """
    schema = make_class({"port": int}, {"port": field(default = 1, doc = "x\x08 and \x80")})
    file = tmp_path / f"template.{cfg_type}"
    text = template_text(schema, cfg_type)
    assert "# x\\x08 and \\x80" in text
    file.write_text(text, encoding = "utf-8")
    assert schema.load(file) == schema(port = 1)
