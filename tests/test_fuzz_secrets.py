"""
Rule 3 as a property: a secret, wherever it comes from (a file, the environment, an override, a `.env` file, a `_FILE`
variable, a secrets directory, a `__post_init__`'s message, a direct construction or assignment), is shown by nothing:
no `str`, `repr`, traceback, `errors()`, `json()`, pickled error, warning, `FrozenConfigError`, `to_text`, `to_dict`,
nor the `ValueError` of a variable, an override or a `.env` line. (`oracles.shown_texts` says what is looked at.)

The secrets are text no message holds by chance: the marker `S3cr3t` and a tail, or one to three cuneiform signs
(short ones: what is around a mask must not tell them either). The hand-written classes (`Vault` ...) take secrets from
every source; generated schemas (`strategies.MARKED_LEAVES`: every secret marked) take them at any depth, in every
shape a field may hold one, right and wrong, through `from_dict` and a file of every format.
"""
import pytest

pytest.importorskip("hypothesis")

from pathlib import Path
from typing import Any
import json

from hypothesis import given, strategies as st
import tomli_w

from cfgcast import ConfigError, FrozenConfigError, optional, parse_overrides, sources_of, to_dict, write
from fuzzing.apps import SECRET_MARK, Checked, Frozen, Lenient, Vault, scratch
from fuzzing.oracles import LOAD_ERRORS, no_secret_in, outcome, outcome_things
from fuzzing.strategies import MARKED_LEAVES, Schema, copy_data, data_for, faulty, schemas

try:
    import yaml
    FORMATS = ["json", "toml", "yaml"]
except ImportError:
    yaml = None
    FORMATS = ["json", "toml"]


#* Printable, and in no message, key or path cfgcast writes.
_CUNEIFORM = st.characters(min_codepoint = 0x12000, max_codepoint = 0x12399)
SECRETS: st.SearchStrategy[str] = st.one_of(
    st.text(_CUNEIFORM, min_size = 1, max_size = 3),
    st.text(st.characters(exclude_categories = ("Cs", "Cc")), max_size = 6).map(lambda tail: SECRET_MARK + tail),
    )
#* A value of a field that is no secret, wrong: so a load with a secret in it fails, and its error is looked at.
WRONG_COUNT = st.sampled_from([None, "x", "1", [1], {"a": 1}])


def _file(folder: Path, cfg_type: str, data: dict[str, Any]) -> Path:
    file = folder / f"app.{cfg_type}"
    if cfg_type == "json":
        file.write_text(json.dumps(data), encoding = "utf-8")
    elif cfg_type == "toml":
        file.write_text(tomli_w.dumps(_no_none(data)), encoding = "utf-8")
    else:
        file.write_text(yaml.safe_dump(data, allow_unicode = True), encoding = "utf-8")
    return file


def _no_none(data: Any) -> Any:
    """Data without its nulls (TOML has none)."""
    if isinstance(data, dict):
        return {key: _no_none(value) for key, value in data.items() if value is not None}
    if isinstance(data, list):
        return [_no_none(value) for value in data if value is not None]
    return data


def _check(result: Any, secrets: list[str]) -> None:
    things = outcome_things(result)
    if result.value is not None:
        try:
            things.append(sources_of(result.value))
        except ValueError:
            pass
    no_secret_in(things, secrets)


@st.composite
def _vault_data(draw: st.DrawFn, secrets: list[str]) -> dict[str, Any]:
    """Data for `Vault` with the secrets where secrets go, right or wrong, and now and then as an unknown key's value."""
    first, *rest = secrets
    data: dict[str, Any] = {
        "name": "app",
        "token": draw(st.sampled_from([first, [first], {"k": first}, None])) if draw(st.booleans()) else first,
        "tokens": [*rest, draw(st.sampled_from([first, 1, [first]]))],
        "by_name": {"k": draw(st.sampled_from([first, [first], {"k": first}]))},
        }
    if draw(st.booleans()):
        data["count"] = draw(WRONG_COUNT)
    if draw(st.booleans()):
        data["zz-unknown"] = first
    if draw(st.booleans()):
        del data["name"]
    return data


@pytest.mark.fuzz
@given(st.lists(SECRETS, min_size = 1, max_size = 3, unique = True), st.data(), st.sampled_from(FORMATS))
def test_a_secret_in_a_file_is_never_shown(secrets: list[str], data: st.DataObject, cfg_type: str) -> None:
    raw = data.draw(_vault_data(secrets), label = "data")
    if cfg_type == "toml":
        raw = {key: value for key, value in raw.items() if value is not None and not (isinstance(value, list) and None in value)}
    with scratch() as folder:
        _check(outcome(lambda: Vault.load(_file(folder, cfg_type, raw))), secrets)
        lenient = {"name": data.draw(st.sampled_from(["x", None, [1]])), "token": secrets[0], "zz": secrets[0], "yy": {"a": secrets[0]}}
        lenient = {key: value for key, value in lenient.items() if value is not None or cfg_type != "toml"}
        _check(outcome(lambda: Lenient.load(_file(folder, cfg_type, lenient))), secrets)
    _check(outcome(lambda: Vault.from_dict(raw), (ConfigError,)), secrets)


@pytest.mark.fuzz
@given(st.lists(SECRETS, min_size = 1, max_size = 3, unique = True), st.data())
def test_a_secret_in_the_environment_an_override_or_a_dotenv_is_never_shown(secrets: list[str], data: st.DataObject) -> None:
    first = secrets[0]
    count = data.draw(st.sampled_from(["x", "1", "[1]"]), label = "count")
    tokens = data.draw(st.sampled_from([json.dumps(secrets), "[" + first, ", ".join(secrets), "{" + first]), label = "tokens")
    env = {"APP_NAME": "app", "APP_TOKEN": first, "APP_TOKENS": tokens, "APP_COUNT": count, "APP_BY_NAME": "{\"k\": " + json.dumps(first) + "}",
           "APP_ZZ": first}
    _check(outcome(lambda: Vault.load([], env_prefix = "APP_", env = env)), secrets)

    overrides: dict[str, Any] = {"token": data.draw(st.sampled_from([first, [first], {"k": first}])), "count": count, "zz": first}
    with scratch() as folder:
        base = _file(folder, "json", {"name": "app", "token": "plain"})
        _check(outcome(lambda: Vault.load(base, overrides = overrides)), secrets)
        arguments = data.draw(st.permutations([f"token={first}", f"tokens={tokens}", f"count={count}", first, f"by_name={{{first}"]), label = "arguments")
        _check(outcome(lambda: parse_overrides(arguments, Vault)), secrets)
        _check(outcome(lambda: Vault.load(base, overrides = parse_overrides([f"token={first}", f"count={count}"], Vault))), secrets)

        #* A .env file: good lines, and lines that are no KEY=VALUE, with the secret in them.
        lines = data.draw(st.lists(st.sampled_from([
            f"APP_TOKEN={first}", f"APP_TOKEN=\"{first}\"", f"APP_TOKEN='{first}'", f"export APP_TOKENS={tokens}",
            f"APP_COUNT={count}", first, f"APP_TOKEN=\"{first}", f"APP_TOKEN=\"x\" {first}", f"= {first}",
            ]), min_size = 1, max_size = 4), label = "dotenv")
        dotenv = folder / ".env"
        dotenv.write_text("\n".join(lines) + "\n", encoding = "utf-8")
        _check(outcome(lambda: Vault.load(base, env_prefix = "APP_", env = {}, env_file = [optional(folder / "none.env"), dotenv])), secrets)


@pytest.mark.fuzz
@given(st.lists(SECRETS, min_size = 1, max_size = 3, unique = True), st.data())
def test_a_secret_from_a_file_variable_or_a_secrets_directory_is_never_shown(secrets: list[str], data: st.DataObject) -> None:
    first = secrets[0]
    with scratch() as folder:
        held = folder / "token.txt"
        held.write_bytes(data.draw(st.sampled_from([first.encode(), first.encode() + b"\n", b"\xff" + first.encode()]), label = "file"))
        env = {"APP_TOKEN_FILE": str(held), "APP_NAME": "app", "APP_COUNT": data.draw(st.sampled_from(["1", "x"]))}
        if data.draw(st.booleans()):
            env["APP_TOKEN"] = first                                # both ways: a ValueError that names the two
        _check(outcome(lambda: Vault.load([], env_prefix = "APP_", env = env), (*LOAD_ERRORS, OSError)), secrets)
        directory = folder / "secrets"
        directory.mkdir()
        (directory / "token").write_bytes(data.draw(st.sampled_from([first.encode(), b"\xff" + first.encode()]), label = "secrets_dir"))
        (directory / "zz").write_text(first, encoding = "utf-8")
        base = _file(folder, "json", {"name": "app", "count": data.draw(st.sampled_from([1, "x"]))})
        _check(outcome(lambda: Vault.load(base, secrets_dir = directory), (*LOAD_ERRORS, OSError)), secrets)


@pytest.mark.fuzz
@given(SECRETS, SECRETS, st.sampled_from([-1, 1]), st.sampled_from([True, False]))
def test_a_secret_in_a_post_init_message_is_never_shown(token: str, password: str, count: int, by_file: bool) -> None:
    data = {"token": token, "db": {"host": "h", "password": password}, "count": count}
    with scratch() as folder:
        result = outcome(lambda: Checked.load(_file(folder, "json", data)) if by_file else Checked.from_dict(data))
    assert isinstance(result.error, ConfigError)
    assert [problem["type"] for problem in result.problems] == ["post_init"]
    assert result.error.__cause__ is None                       # its text holds the secret: not the cause
    _check(result, [token, password])


@pytest.mark.fuzz
@given(st.lists(SECRETS, min_size = 2, max_size = 3, unique = True), st.data())
def test_a_secret_in_a_direct_construction_or_an_assignment_is_never_shown(secrets: list[str], data: st.DataObject) -> None:
    first, second = secrets[0], secrets[1]
    wrong = data.draw(st.sampled_from([[first], {"k": first}, (first,), {first}]), label = "wrong")
    _check(outcome(lambda: Vault(name = "app", token = wrong), (ConfigError,)), secrets)
    _check(outcome(lambda: Vault(name = "app", token = first, tokens = [second, object()]), (ConfigError,)), secrets)
    _check(outcome(lambda: Vault(name = "app", token = first, by_name = {"k": [second]}), (ConfigError,)), secrets)
    vault = Vault(name = "app", token = first, tokens = [second], by_name = {"k": second})
    no_secret_in([vault], secrets)

    def assign() -> None:
        vault.token = wrong                                          # type: ignore[assignment]

    _check(outcome(assign, (ConfigError,)), secrets)
    frozen = Frozen.from_dict({"token": first, "db": {"host": "h", "password": second}})
    no_secret_in([frozen], secrets)
    for change in (lambda: setattr(frozen, "token", second), lambda: setattr(frozen.db, "password", first), lambda: delattr(frozen, "token")):
        result = outcome(change, (FrozenConfigError,))
        assert isinstance(result.error, FrozenConfigError)
        _check(result, secrets)


@pytest.mark.fuzz
@given(st.lists(SECRETS, min_size = 1, max_size = 2, unique = True), st.data())
def test_a_secret_in_an_ini_file_that_does_not_parse_is_never_shown(secrets: list[str], data: st.DataObject) -> None:
    #* configparser's own errors echo the line (ParsingError, MissingSectionHeaderError) or name a key: read_ini
    #* says the file and the line only. A secret typed without its "=", before any section, twice, on a bad header.
    first, *rest = secrets
    #* A header left open stays open: a secret ending in "]" would close it (`[S3cr3t]`, a section of that name, which is a
    #* key and is named, as every key is: found by the deep run, 2026-12-20).
    lines = data.draw(st.lists(st.sampled_from([
        "[DEFAULT]", "name = app", f"token = {first}", f"token {first}", first, f"[{first.rstrip(']')}", f"  {first}", "[db]",
        f"token: {first}", *(f"tokens = {each}" for each in rest),
        ]), min_size = 1, max_size = 6), label = "lines")
    with scratch() as folder:
        file = folder / "app.ini"
        file.write_text("\n".join(lines) + "\n", encoding = "utf-8")
        _check(outcome(lambda: Vault.load(file)), secrets)


# ── generated schemas ───────────────────────────────────────────────────────

#* A secret where a secret field is, in a shape that field may refuse: a list, a dictionary, nested, around a space.
_WRONG_SHAPES = st.sampled_from([
    [SECRET_MARK + "L"], {"k": SECRET_MARK + "D"}, {"k": [SECRET_MARK + "N"]}, [[SECRET_MARK + "LL"]], f" {SECRET_MARK} ", 7,
    ])


def _wreck(draw: Any, schema: Schema, node: dict[str, Any]) -> None:
    """Now and then a secret field's value swapped for a wrong shape with the marker in it, at any depth (in place)."""
    for spec in schema.fields:
        if spec.key not in node:
            continue
        kind, value = spec.kind, node[spec.key]
        below = kind.schema if kind.schema is not None else (kind.inner.schema if kind.inner is not None else None)
        if below is not None:
            items = list(value.values()) if kind.shape == "sections" and isinstance(value, dict) else (
                list(value) if kind.shape == "sections" and isinstance(value, list) else [value]
                )
            for item in items:
                if isinstance(item, dict):
                    _wreck(draw, below, item)
        elif kind.secret and draw(st.booleans()):
            node[spec.key] = draw(_WRONG_SHAPES)
    if draw(st.integers(0, 3)) == 0:
        node["zz-secret"] = SECRET_MARK + "U"                    # an unknown key's value: in no message, nor the warning


@pytest.mark.fuzz
@given(st.data(), st.sampled_from([*FORMATS, "ini"]))
def test_a_secret_of_a_generated_schema_is_never_shown(data: st.DataObject, cfg_type: str) -> None:
    schema = data.draw(schemas(leaves = MARKED_LEAVES), label = "schema")
    #* Mistakes next to the secrets (a key dropped, a wrong value, an unknown key): the error is looked at.
    raw, _ = data.draw(faulty(schema), label = "faulty")
    _check(outcome(lambda: schema.cls.from_dict(copy_data(raw)), (ConfigError,)), [SECRET_MARK])
    #* Valid: the instance, and what it is written as, then loaded back (every format, ini too).
    valid = schema.cls.from_dict(data.draw(data_for(schema), label = "valid"))
    no_secret_in([valid], [SECRET_MARK])
    with scratch() as folder:
        file = folder / f"app.{cfg_type}"
        written = outcome(lambda: write(valid, file), (ValueError, TypeError))
        _check(written, [SECRET_MARK])                              # a refusal names the key, never the value
        if written.error is None:
            _check(outcome(lambda: schema.cls.load(file)), [SECRET_MARK])
        #* The secrets in wrong shapes: through from_dict, and a file of a format that holds the shapes.
        wrecked = to_dict(valid, plain = True, reveal_secrets = True)
        _wreck(data.draw, schema, wrecked)
        _check(outcome(lambda: schema.cls.from_dict(copy_data(wrecked)), (ConfigError,)), [SECRET_MARK])
        if cfg_type != "ini":
            _check(outcome(lambda: schema.cls.load(_file(folder, cfg_type, wrecked))), [SECRET_MARK])


# ── found by the fuzz tests, kept ───────────────────────────────────────────

@pytest.mark.parametrize(("text", "said"), [
    ("[DEFAULT]\nname = app\ntoken S3cr3t-pasted\n", "app.ini:3: not a key = value line, a [section] header or a comment"),
    ("S3cr3t-pasted\n[DEFAULT]\nname = app\n", "app.ini:1: a line before the first [section] header (the top-level keys go under [DEFAULT])"),
    ("[DEFAULT]\ntoken = S3cr3t-pasted\ntoken = S3cr3t-pasted\n", "app.ini:3: the key token is written twice in [DEFAULT]"),
    ("[db]\nhost = h\n[db]\npassword = S3cr3t-pasted\n", "app.ini:3: the section [db] is written twice"),
    ])
def test_a_secret_on_a_malformed_ini_line_is_never_shown(tmp_path: Path, text: str, said: str) -> None:
    file = tmp_path / "app.ini"
    file.write_text(text, encoding = "utf-8")
    result = outcome(lambda: Vault.load(file))
    assert type(result.error) is ValueError
    assert str(result.error) == f"{tmp_path / said}"
    assert result.error.__cause__ is None and result.error.__context__ is None    # configparser's error isn't carried either
    _check(result, ["S3cr3t-pasted"])


def test_a_pickled_error_of_a_direct_construction_holds_no_secret() -> None:
    import pickle

    with pytest.raises(ConfigError) as caught:
        Vault(name = "app", token = ["S3cr3t-direct"], count = "x")    # type: ignore[arg-type]
    error = caught.value
    assert b"S3cr3t-direct" not in pickle.dumps(error)
    assert not any("S3cr3t-direct" in text for problem in error.problems for text in (str(problem), repr(problem)))
    token, count = error.problems
    assert token.value == "**********" and str(token) == "token: expected type: 'enforced.data_types.SecretStr', got type 'list'"
    assert count.value == "x"                                       # no secret: enforced's own problem, as it was
    back = pickle.loads(pickle.dumps(error))
    assert type(back) is ConfigError and str(back) == str(error) and back.errors() == error.errors()
    assert [str(problem) for problem in back.problems] == [str(problem) for problem in error.problems]
    assert error.errors()[0]["msg"] == "expected type: 'enforced.data_types.SecretStr', got type 'list'"   # not "got type 'str'" (the mask's)
