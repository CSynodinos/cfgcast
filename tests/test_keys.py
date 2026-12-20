"""`cfgcast.field` and keys that are no Python names: `field(key = ...)`, `class App(Config, keys = "kebab-case")`."""
from typing import ClassVar
import dataclasses
import warnings

import pytest

from enforced.data_types import SecretStr
from cfgcast import Config, ConfigError, ConfigWarning, field, to_dict, write
from cfgcast._base import SECTIONS_ATTR
from cfgcast._hints import key_of, keys_of, said


class Pool(Config, keys = "kebab-case"):
    max_size: int = 10
    min_size: int = field(default = 1, doc = "connections kept open")
    class_: str = "a"
    raw_name: str = field(default = "x", key = "raw_name")              # its own key wins over the style


class App(Config):
    name: str
    type_: str = field(key = "type")
    pool: Pool = field(default_factory = Pool, key = "db-pool")
    tags: list[str] = field(default_factory = list, key = "Tags")
    token: SecretStr = field(default = SecretStr("t"), key = "api-token")


# ── field ───────────────────────────────────────────────────────────────────

def test_field_is_a_dataclasses_field_that_remembers_key_and_doc():
    by_name = {f.name: f for f in dataclasses.fields(Pool)}
    assert said(by_name["min_size"], "doc") == "connections kept open" and said(by_name["min_size"], "key") is None
    assert said(by_name["max_size"], "key") is None and said(by_name["raw_name"], "key") == "raw_name"
    assert Pool().min_size == 1 and App(name = "a", type_ = "b").pool == Pool()


def test_field_keeps_the_callers_metadata_and_the_other_arguments():
    class C(Config):
        a: int = field(default = 1, metadata = {"mine": 2}, repr = False)
        b: list[int] = field(default_factory = list)
        c: int = field(init = False, default = 3)

    by_name = {f.name: f for f in dataclasses.fields(C)}
    assert by_name["a"].metadata["mine"] == 2 and by_name["a"].repr is False
    assert C().b == [] and C().c == 3 and "c" not in to_dict(C())


@pytest.mark.parametrize("bad", [{"key": ""}, {"key": 3}, {"doc": "  "}, {"doc": b"x"}])
def test_field_refuses_a_key_or_doc_that_is_no_text(bad):
    with pytest.raises(TypeError, match = "must be text that isn't empty"):
        field(**bad)


def test_field_refuses_a_default_and_a_factory_together():
    with pytest.raises(ValueError):
        field(default = 1, default_factory = int)


def test_dataclasses_field_still_works_in_a_cfg_class():
    class C(Config):
        items: list[int] = dataclasses.field(default_factory = list)

    assert C.from_dict({"items": ["1"]}).items == [1]


# ── keys ────────────────────────────────────────────────────────────────────

def test_the_keys_of_a_class():
    assert list(keys_of(Pool)) == ["max-size", "min-size", "class", "raw_name"]
    assert list(keys_of(App)) == ["name", "type", "db-pool", "Tags", "api-token"]
    assert key_of(App, dataclasses.fields(App)[1]) == "type"
    assert list(getattr(App, SECTIONS_ATTR)) == ["db-pool"]


def test_from_dict_and_to_dict_use_the_keys_and_attributes_the_names():
    data = {"name": "n", "type": "web", "db-pool": {"max-size": "5", "class": "b"}, "Tags": ["x"], "api-token": "s"}
    app = App.from_dict(data)
    assert (app.type_, app.pool.max_size, app.pool.class_, app.tags) == ("web", 5, "b", ["x"])
    assert to_dict(app, reveal_secrets = True, plain = True) == {
        "name": "n", "type": "web", "db-pool": {"max-size": 5, "min-size": 1, "class": "b", "raw_name": "x"},
        "Tags": ["x"], "api-token": "s"}
    assert App.from_dict(to_dict(app)) == app


def test_a_kebab_style_is_of_its_class_only():
    assert "db-pool" in keys_of(App) and "type_" not in keys_of(App) and "api_token" not in keys_of(App)

    class Outer(Config, keys = "kebab-case"):
        inner_part: App

    assert list(keys_of(Outer)) == ["inner-part"] and "type" in keys_of(App)


def test_the_fields_name_in_a_file_is_an_unknown_key_that_names_the_key():
    with pytest.raises(ConfigError) as caught:
        App.from_dict({"name": "n", "type_": "web", "db-pool": {"max_size": 3}})
    found = {tuple(e["loc"][1:]): e for e in caught.value.errors()}
    assert set(found) == {("type_",), ("type",), ("db-pool", "max_size")}
    assert found[("type_",)]["type"] == "unknown" and "the key of this field is 'type'" in found[("type_",)]["msg"]
    assert "the key of this field is 'max-size'" in found[("db-pool", "max_size")]["msg"]
    assert found[("type",)]["type"] == "missing"
    assert found[("type_",)]["ctx"]["suggestion"] == "type" and found[("db-pool", "max_size")]["ctx"]["suggestion"] == "max-size"
    assert "input" not in found[("type_",)]


def test_a_near_miss_of_a_fields_name_suggests_its_key():
    with pytest.raises(ConfigError) as caught:
        App.from_dict({"name": "n", "type": "w", "db-pool": {"max_sise": 3, "Min-Size": 2}, "api_tokn": "hunter2"})
    found = {tuple(e["loc"][1:]): e for e in caught.value.errors()}
    assert found[("db-pool", "max_sise")]["msg"] == "key not in the schema (did you mean 'max-size'?)"
    assert found[("db-pool", "Min-Size")]["ctx"]["suggestion"] == "min-size"
    assert found[("api_tokn",)]["ctx"]["suggestion"] == "api-token" and "hunter2" not in str(caught.value)


def test_a_wrong_value_is_reported_at_its_key_and_a_secret_stays_masked():
    with pytest.raises(ConfigError) as caught:
        App.from_dict({"name": "n", "type": "w", "db-pool": {"max-size": "many"}, "Tags": [1, "a"], "api-token": 5})
    found = {tuple(e["loc"][1:]): e for e in caught.value.errors()}
    assert set(found) == {("db-pool", "max-size"), ("Tags", 0), ("api-token",)}
    assert found[("api-token",)]["input"] == "**********"
    assert "db-pool.max-size" in str(caught.value) and "max_size" not in str(caught.value)


def test_an_ignored_key_under_lenient_names_the_keys():
    class Loose(Config, strict = False, keys = "kebab-case"):
        max_size: int = 1

    with pytest.warns(ConfigWarning, match = "max_size"):
        assert Loose.from_dict({"max_size": 2, "max-size": 3}).max_size == 3


@pytest.mark.parametrize("suffix", ["json", "toml", "yaml", "ini"])
def test_every_format_writes_and_reads_the_keys(tmp_path, suffix):
    if suffix == "yaml":
        pytest.importorskip("yaml")
    app = App(name = "n", type_ = "web", pool = Pool(max_size = 7, min_size = 2), tags = ["a", "b"])
    path = tmp_path / f"app.{suffix}"
    write(app, path)
    text = path.read_text()
    assert "max-size" in text and "db-pool" in text and "type_" not in text and "max_size" not in text
    loaded = App.load(path)
    assert loaded.pool == Pool(max_size = 7, min_size = 2) and loaded.tags == ["a", "b"] and loaded.type_ == "web"


def test_a_value_by_the_fields_name_is_refused():
    with pytest.raises(ConfigError, match = "the key of this field is 'type'"):
        App.from_dict({"name": "n", "type_": "x"})


def test_an_environment_variable_names_a_key_with_underscores_in_any_case(tmp_path):
    path = tmp_path / "app.json"
    path.write_text('{"name": "n", "type": "web"}')
    env = {"APP_DB_POOL__MAX_SIZE": "3", "app_type": "job", "APP_TAGS": "a,b", "APP_API_TOKEN": "s", "APP_TYPE_": "no"}
    app = App.load(path, env_prefix = "APP_", env = env)
    assert (app.pool.max_size, app.type_, app.tags, str.__str__(app.token)) == (3, "job", ["a", "b"], "s")


# ── what Config refuses ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_two_fields_with_one_key_are_refused():
    with pytest.raises(TypeError, match = "the fields a and b have the same key 'x'"):
        class C(Config):
            a: int = field(key = "x")
            b: int = field(key = "x")

    with pytest.raises(TypeError, match = "the fields max_size and other have the same key 'max-size'"):
        class D(Config, keys = "kebab-case"):
            max_size: int
            other: int = field(key = "max-size")

    with pytest.raises(TypeError, match = "the same key 'class'"):
        class E(Config, keys = "kebab-case"):
            class_: int
            class__: int


def test_a_class_variable_is_no_field_and_takes_no_key():
    class C(Config, keys = "kebab-case"):
        max_size_: ClassVar[int] = 3
        max_size: int = 1

    assert list(keys_of(C)) == ["max-size"]


def test_a_key_style_that_does_not_exist_is_refused():
    with pytest.raises(TypeError, match = "keys must be None, one of 'kebab-case' or a function of a field's name"):
        type("Camel", (Config,), {}, keys = "camel")


# ── keys as a function ──────────────────────────────────────────────────────

def _camel(name: str) -> str:
    first, *rest = name.split("_")
    return first + "".join(part.title() for part in rest)


class Camel(Config, keys = _camel):
    max_size: int = 10
    retry_delay_ms: int = 100
    raw_name: str = field(default = "x", key = "raw_name")              # its own key wins over the function


def test_a_function_gives_the_keys_of_its_class():
    assert list(keys_of(Camel)) == ["maxSize", "retryDelayMs", "raw_name"]
    camel = Camel.from_dict({"maxSize": "3", "retryDelayMs": 5})
    assert (camel.max_size, camel.retry_delay_ms) == (3, 5) and to_dict(camel) == {"maxSize": 3, "retryDelayMs": 5, "raw_name": "x"}


def test_a_functions_keys_are_said_in_messages_and_suggested():
    with pytest.raises(ConfigError) as caught:
        Camel.from_dict({"max_size": 1, "retrydelayms": 2})
    found = {tuple(e["loc"][1:]): e for e in caught.value.errors()}
    assert found[("max_size",)]["msg"] == "key not in the schema (the key of this field is 'maxSize')"
    assert found[("retrydelayms",)]["ctx"]["suggestion"] == "retryDelayMs"


def test_a_function_is_inherited_and_a_section_says_its_own():
    class Prod(Camel):
        replica_count: int = 1

    class Outer(Config, keys = str.upper):
        inner_part: Camel = field(default_factory = Camel)

    assert list(keys_of(Prod)) == ["maxSize", "retryDelayMs", "raw_name", "replicaCount"]
    assert list(keys_of(Outer)) == ["INNER_PART"] and Outer.from_dict({"INNER_PART": {"maxSize": 2}}).inner_part.max_size == 2


@pytest.mark.parametrize("suffix", ["json", "toml", "yaml", "ini"])
def test_a_functions_keys_are_written_and_read(tmp_path, suffix):
    if suffix == "yaml":
        pytest.importorskip("yaml")
    path = tmp_path / f"camel.{suffix}"
    write(Camel(max_size = 7), path)
    assert "maxSize" in path.read_text() and "max_size" not in path.read_text()
    assert Camel.load(path) == Camel(max_size = 7)


@pytest.mark.parametrize("style, said", [
    (lambda name: "", "must give text that isn't empty, got ''"),
    (lambda name: "  ", "must give text that isn't empty, got '  '"),
    (lambda name: 3, "must give text that isn't empty, got 3"),
    (lambda name: None, "must give text that isn't empty, got None"),
    (lambda name: name[10], r"failed on it \(IndexError: string index out of range\)"),
    ])
def test_a_function_that_gives_no_key_is_refused_naming_the_field(style, said):
    with pytest.raises(TypeError, match = rf"\.Bad\.size: keys = .*<lambda> {said}"):
        class Bad(Config, keys = style):
            size: int = 1


def test_a_function_that_gives_two_fields_one_key_is_refused():
    with pytest.raises(TypeError, match = "the fields max_size and maxsize have the same key 'MAXSIZE'"):
        class C(Config, keys = lambda name: name.replace("_", "").upper()):
            max_size: int = 1
            maxsize: int = 2


def test_a_function_is_not_asked_for_a_field_with_its_own_key():
    asked = []

    class C(Config, keys = lambda name: asked.append(name) or name.upper()):
        a: int = 1
        b: int = field(default = 2, key = "bee")

    assert "b" not in asked and list(keys_of(C)) == ["A", "bee"]


def test_no_warning_where_every_key_is_known():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        App.from_dict({"name": "n", "type": "w"})
