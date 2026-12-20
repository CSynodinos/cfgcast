# Changelog

All notable changes to cfgcast. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
the project uses [semantic versioning](https://semver.org/) (before 1.0, a minor or patch release may still change
the API; such changes are listed under **Changed** and marked **breaking**).

## [0.2.0] - 2026-12-20

Requires enforced 0.5.1 or later.

### Added

- **"Did you mean?" for an unknown key.** A field's Python name where the file must have another key gives that
  key (`the key of this field is 'max-size'`); a near miss of a key of the same level gives that key
  (`db.prot: key not in the schema (did you mean 'port'?)`). It is in the problem's `ctx["suggestion"]` and in the
  `ConfigWarning` of `strict = False`; it names keys only, never values.
- **`keys` takes a function** of a field's name (`class App(Config, keys = str.upper)`), besides `"kebab-case"`,
  inherited like it. A result that isn't text, is empty, or raises is a `TypeError` at the class statement naming
  the field.
- **`template_text(App, "toml")`**: the template `write_template` would write, as text (as `to_text` is to
  `write`), with the same refusals.
- **Several `.env` files**: `env_file = [".env", optional(".env.local")]`, read in order, a later one winning, each
  named in messages and `sources_of`. **`env_file` is a class keyword too**, inherited, the call's argument winning.
- **`secrets_dir`**: a directory of files named after keys (`db__password` is `db.password`), each file's text the
  value, over the files and under `.env` and the environment; a load argument and a class keyword,
  `optional(...)` for one that may be absent. Problems and errors name the file, never its text.
- **`section_files`**: a list, tuple or dictionary of sections read one file per item
  (`App.load("fleet.toml", section_files = {"servers": "servers/*.toml"})`), from a glob (sorted) or a list of
  files, each item in its own format (a dictionary's key is the file's stem). A problem and `sources_of` name the
  item's file and line.

### Changed

- **The order of the layers** is now: files < `section_files` < `secrets_dir` < `env_file`s < the environment <
  `overrides`.
- **After a write the directory is fsynced too** (POSIX), so a replaced file survives a power cut; a failure there
  doesn't undo the write.
- The `TypeError` for a `keys` style that doesn't exist names the function form too; the one for `env_file` says
  "a path or a list of paths". `env_file` as a class keyword without an `env_prefix` is a `TypeError`.
- **enforced 0.5.1** or later is required (it was 0.2.0).
- **The README is short**, as kremy's is: each topic in full is a page of the
  [documentation site](https://csynodinos.github.io/cfgcast/) (a schema, loading, when something is wrong, writing
  files and templates, format details), and the examples of the README and of every page are run by the tests.
- Tests: fuzz tests (Hypothesis) and a soak test, run small in every `pytest` and hard with
  `pytest -m "fuzz or soak" --fuzz deep --soak 5000`; a test workflow on GitHub Actions (Linux and Windows, 3.13,
  3.14 and 3.15 as a pre-release, free-threaded 3.14t, a run without the extras, coverage, mypy, the build, the
  site; the fuzz and soak tests hard at every push, and for hours weekly).

### Fixed

Found by the new fuzz tests.

- **A secret could be shown** (two ways, both closed):
  - an ini file that doesn't parse: configparser's error echoed the line, so a secret written without its `=` was
    shown. It is now a `ValueError` naming the file and the line, never its text
    (`app.ini:3: not a key = value line, a [section] header or a comment`). **It was a `configparser.Error`**: a
    bad ini file is a `ValueError` now, as a bad JSON or TOML file is.
  - a `ConfigError` of a direct construction or assignment (`Vault(token = ["..."])`) held the value in
    `error.problems` and in its pickle. A problem of a secret field has `**********` as its value now.
- The `ValueError` for a variable (or a `_FILE`'s file) that starts as JSON and isn't, or isn't UTF-8, no longer
  holds the text in its `__context__` (the decode error's `doc` / `object`).
- `JSONDecodeError` / `TOMLDecodeError` from `load` no longer carry the file's text in `doc` (a pickled error held
  it); the line and column are kept.
- A file nested deeper than its parser goes (YAML and TOML at about 500 levels) is a `ValueError`
  (`app.toml: nested too deeply to be read`), not a `RecursionError`; the same for JSON in a variable or an override,
  and two deep files are layered without one.
- `write` / `to_text` refuse up front, naming the key, what TOML or ini would lose: a `None` whose field has no
  default or another one (the file then said "missing", or loaded the default), a `None` in a dictionary, a list of sections in ini even
  when empty (it was written `servers =`, which loading refused), and a key of a dictionary of sections with a line
  break in ini (it went into the `[section]` header, and the file didn't parse).
- TOML: a section whose every value is `None` is written as an empty table (`[db]`); its header was left out, and
  loading said the section was missing.
- Templates: the placeholder of a required `date`, `datetime`, `time`, `Decimal` or `UUID` (also in a union, a list
  or a dictionary) was `""`, which doesn't load once the `#` is taken off; it is a value of its type now
  (`1970-01-01`, `00:00:00`, `"0"`, the zero UUID). A dictionary to fill in is a section (`#[names]`) in ini and
  TOML; in YAML an empty dictionary default is `names: {}` (it was null, and the template didn't load as written),
  and the example item of a section with no keys is `- {}`.
- ini: a dictionary of lists (`dict[str, list[str]]`) is read back (`k = x, y` in its section is split); it was
  written but loaded as text.
- Templates: a `doc` with a character that isn't printable (a control character) is escaped in its comment
  (`# x\x08`); TOML and YAML refused the comment, and the template didn't load.
- The test suite passes without PyYAML (six tests skip their YAML part).

## [0.1.1] - 2026-11-27

### Changed

- **Colours are optional.** clitint is no longer a dependency: `pip install "cfgcast[colour]"` installs it and
  colours messages on a terminal, as `enforced[colour]` does. Without it every message is plain text, and
  `turn_colours_off` / `turn_colours_on` are still there and do nothing. If you want coloured messages, install
  the `colour` extra: an upgrade from 0.1.0 without it gives plain ones.

## [0.1.0] - 2026-11-27

The first release. Requires Python 3.13 or later and enforced 0.2.0.

### Added

- **Configurations as classes.** A class below `Config` is a schema: each annotated attribute is a key, its type
  says what the value must be, a default makes it optional. Every value is checked and converted by enforced
  (`coerce` and `deep` always on). Instances are frozen, keyword-only dataclasses.
- **Options as class keywords**: `strict` (unknown keys refused, the default; `False` ignores them with a
  warning), `frozen`, `env_prefix`, and `keys = "kebab-case"`.
- **Inheritance**: a class below a configuration is one too, with the fields above it and its own. `strict`,
  `env_prefix` and `keys` are inherited; `frozen` is set by each class.
- **Sections**: a field whose type is another configuration (or a plain dataclass) is a nested table. Lists,
  tuples and dictionaries of sections (`list[Server]`, `dict[str, Server]`) are built item by item.
- **Formats**: JSON, TOML, ini (`.ini`, `.cfg`) and YAML (with `cfgcast[yaml]`), read and written. YAML is read
  with YAML 1.2 booleans (`no` stays `"no"`). ini gets nesting (`[db.pool]`) and lists (`a, b, c`).
- **Loading** with `App.load(file)` or `App.from_dict(data)`, both typed for checkers (`App.load` gives an
  `App`):
  - several files in layers, a later file winning; `optional("local.toml")` for one that may be absent;
  - environment variables with a prefix (`APP_DB__PORT` is `db.port`), a `.env` file, and secrets from files
    (`APP_DB__PASSWORD_FILE`);
  - `section = "tool.myapp"` for one table of a bigger file such as `pyproject.toml`;
  - `overrides` for one run, and `parse_overrides(sys.argv[1:], App)` to make them from `db.port=9090` texts.
- **Every problem at once**: one `ConfigError` with each problem's source, line and key path
  (`app.toml:12: db.port: ...`), and `errors()` / `json()` in pydantic's shape. An exception raised by a
  `__post_init__` is a problem like the others.
- **Secrets are never shown**: a `SecretStr` value is masked in every message, `errors()`, warning and `repr`;
  an unknown key's value is never shown at all.
- **`sources_of(app)`**: where each value came from, by key path (`file:line`, a variable, `overrides`, or
  `(default)`).
- **Writing**: `write(app, file)` in any format, every key written, the file replaced whole or not at all.
  `to_text(app)` gives the same text with secrets masked; `to_dict(app, plain = True)` only what JSON holds.
- **Templates**: `write_template(App, "app.toml")` writes every key with its default, type and doc, required
  keys and secrets commented out (TOML, YAML, ini). `field(doc = ...)` adds a line above a key.
- **`field(key = ...)`** for keys that aren't Python names (`max-size`, `class`).
- **Dates and durations**: dates and times in every format; a `timedelta` is text with a unit (`1h30m`,
  `PT30S`), written in the short form. A `date` field takes a day, not a moment.
- **`FrozenConfigError`** for an assignment to a frozen configuration: a `dataclasses.FrozenInstanceError` that
  names the key path, never the value.
- **`ConfigWarning`** names the keys `strict = False` ignored, and where the class is written.
- **Coloured messages** on a terminal (clitint), switched off with `CLITINT_COLOURS_OFF=1`, `NO_COLOR` or
  `turn_colours_off()`.

[0.2.0]: https://github.com/CSynodinos/cfgcast/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/CSynodinos/cfgcast/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/CSynodinos/cfgcast/releases/tag/v0.1.0
