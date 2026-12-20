<div align="center">

# cfgcast

**Typed configuration files for Python: JSON, TOML, ini and YAML loaded into a class, every value checked.**

[![PyPI](https://img.shields.io/pypi/v/cfgcast)](https://pypi.org/project/cfgcast/)
[![tests](https://github.com/CSynodinos/cfgcast/actions/workflows/tests.yml/badge.svg)](https://github.com/CSynodinos/cfgcast/actions/workflows/tests.yml)
[![codecov](https://codecov.io/gh/CSynodinos/cfgcast/graph/badge.svg)](https://codecov.io/gh/CSynodinos/cfgcast)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab)
![Dependencies: enforced, tomli-w](https://img.shields.io/badge/dependencies-enforced%20%7C%20tomli--w-2ea44f)
![Typed](https://img.shields.io/badge/typed-mypy-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)
![Status: work in progress](https://img.shields.io/badge/status-work%20in%20progress-orange)

</div>

Write your configuration as a class with type hints, and cfgcast loads JSON, TOML, ini or YAML into it. Every value
is checked and converted through [enforced](https://pypi.org/project/enforced/), and every problem is reported at
once, with the file, line and key it came from.

```python
from enforced.data_types import Port, SecretStr
from cfgcast import Config, field


class Database(Config):
    host: str
    port: Port = 5432
    password: SecretStr


class App(Config):
    name: str
    db: Database                        # a section: another configuration
    debug: bool = False
    hosts: list[str] = field(default_factory = list)
```

<!-- file: app.toml -->
```toml
name = "shop"
hosts = ["a.example.com", "b.example.com"]

[db]
host = "db.internal"
port = "5433"                           # text is fine: it is converted
password = "s3cret"
```

```python
>>> app = App.load("app.toml")
>>> app.db
Database(host='db.internal', port=Port(5433), password=SecretStr('**********'))
>>> app.db.port + 1, app.db.password.get_secret_value()
(5434, 's3cret')
```

A file with a typo, a port out of range and a password typed as a number:

<!-- file: bad.toml -->
```toml
name = "shop"
debgu = true

[db]
host = "db.internal"
port = 0
password = 1234
```

```python
App.load("bad.toml")
```

<!-- output -->
```text
ConfigError: 3 problems in bad.toml for App:
    bad.toml:2: debgu: key not in the schema (did you mean 'debug'?)
    bad.toml:6: db.port: invalid 'Port': must be between 1 and 65535
    bad.toml:7: db.password: expected type: 'enforced.data_types.SecretStr', got type 'int'
```

- 🧩 **A configuration is a plain dataclass.** Frozen and keyword-only, with `==`, `repr`, pickling and
  `dataclasses.replace`; type checkers understand it fully. Sections are configurations too, alone or in lists and
  dictionaries.
- 🎯 **No guessing.** Values are converted as their annotation says (`"5433"` for a `Port`, `"1h30m"` for a
  `timedelta`), or refused: `name = 1` is an error, never text slipped into a `str`. YAML's `no` stays `"no"`.
- 🛑 **Unknown keys are refused**, so `debgu = true` never leaves you on the default in silence, with the key you
  probably meant.
- 📋 **Every problem at once**, each as `file:line: key path`, clickable in an editor, and as data in pydantic's shape.
- 🔒 **Secrets are never shown**: not in a message, a `repr`, a warning or `to_text`.
- 🥞 **Layers**: several files, environment variables, `.env` files, secrets from files, overrides from the command
  line, and `sources_of(app)` to say where every value came from.
- ✍️ **Writing and templates**: any configuration to any format, whole or not at all, and a commented template of a
  schema with every key.
- 📦 **Two dependencies:** enforced and tomli-w. PyYAML only for YAML, clitint only for colours.

**Contents:** [Install](#install) · [A schema](#a-schema) · [Loading](#loading) ·
[When something is wrong](#when-something-is-wrong) · [Writing a file](#writing-a-file) · [What else](#what-else)

## Install

cfgcast needs Python 3.13 or later:

```bash
pip install cfgcast                   # JSON, TOML, ini
pip install "cfgcast[yaml]"           # and YAML (PyYAML)
pip install "cfgcast[colour]"         # coloured messages on a terminal (clitint)
```

Without `colour`, every message is plain text. With it, messages are coloured on a terminal, and `NO_COLOR`,
`CLITINT_COLOURS_OFF=1` or `turn_colours_off()` turn the colours off.

## A schema

A schema is a class below `Config`: each annotated attribute is a key, its type says what the value must be, and a
default makes it optional. Any type enforced checks works (`Literal`, enums, `Path`, `Decimal`, dates, durations,
`Annotated` rules, enforced's `Port`, `Url`, `Email`, `SecretStr` ...), and the class keywords set the options:

```python
from datetime import timedelta
from typing import Literal


class Server(Config):
    host: str
    port: Port = 8080


class Service(Config, keys = "kebab-case"):         # log_level is the key log-level
    log_level: Literal["debug", "info", "warning"] = "info"
    request_timeout: timedelta = timedelta(seconds = 30)
    servers: list[Server] = field(default_factory = list, doc = "where it runs")
```

<!-- file: service.toml -->
```toml
log-level = "debug"
request-timeout = "1m30s"

[[servers]]
host = "a.internal"

[[servers]]
host = "b.internal"
port = "9090"
```

```python
>>> service = Service.load("service.toml")
>>> service.request_timeout
datetime.timedelta(seconds=90)
>>> service.servers[1]
Server(host='b.internal', port=Port(9090))
```

`strict = False` ignores unknown keys (with a warning that names them), `frozen = False` allows assignment, and a
class below a configuration is one too, with its fields and its own. [Types, dates and durations, sections, `field`,
keys, inheritance and frozen configurations](https://csynodinos.github.io/cfgcast/schemas/).

## Loading

`App.load` takes a file, or a list of files read in layers: a later file wins, sections are merged key by key, and
the result is checked once. Environment variables go over the files (`APP_DB__PORT` is `db.port`), and overrides over
everything; `parse_overrides` makes them from `db.port=9090` texts on a command line.

<!-- file: base.toml -->
```toml
name = "shop"

[db]
host = "localhost"
password = "dev-only"
```

<!-- file: prod.toml -->
```toml
debug = false

[db]
host = "db.prod.internal"
```

```python
>>> from cfgcast import parse_overrides, sources_of
>>> environment = {"APP_DB__PORT": "6543", "APP_DB__PASSWORD": "from-the-vault"}
>>> app = App.load(["base.toml", "prod.toml"], env_prefix = "APP_", env = environment,
...                overrides = parse_overrides(["debug=true"], App))
>>> app
App(name='shop', db=Database(host='db.prod.internal', port=Port(6543), password=SecretStr('**********')), debug=True, hosts=[])
>>> sources_of(app)
{'name': 'base.toml:1', 'db.host': 'prod.toml:4', 'db.port': 'APP_DB__PORT', 'db.password': 'APP_DB__PASSWORD', 'debug': 'overrides', 'hosts': '(default)'}
```

`env` stands in for `os.environ` here; without it, the process's environment is read. `sources_of` holds names,
never values, so it is safe for a start-up log. [`optional` files, `.env` files, secrets from files and directories,
a section of a bigger file (`pyproject.toml`), one file per item of a list](https://csynodinos.github.io/cfgcast/loading/).

## When something is wrong

`App.load` raises one `ConfigError` with every problem, as above. It is both an `enforced.InvalidDataError` and a
`ValueError`, and holds the problems as data, for a log or an API response:

```python
>>> from cfgcast import ConfigError
>>> try:
...     App.load("bad.toml")
... except ConfigError as error:
...     problems = error.errors(include_context = False)
>>> problems[0]
{'type': 'unknown', 'loc': ['bad.toml', 'debgu'], 'msg': "key not in the schema (did you mean 'debug'?)"}
>>> problems[2]["input"]
'**********'
```

`loc` is the source (the file, or the variable), then the key path. The input of a `SecretStr` field is masked, and
an unknown key has no `input` at all, since nothing says its value isn't a secret. With several sources, each problem
starts with the one its value came from (`APP_DB__PORT: db.port: ...`). [Every kind of problem, `__post_init__`
checks, ignored unknown keys and their warning, did you mean](https://csynodinos.github.io/cfgcast/errors/).

## Writing a file

`write(app, "app.yaml")` writes any configuration to any format, every key, a secret as its real text (a
configuration file is where it belongs), whole or not at all. `to_text` is the same text with secrets masked, for a
log, and `template_text` (or `write_template`) a commented template of a schema:

```python
from cfgcast import template_text, to_text

print(to_text(app, "toml"))
```

<!-- output -->
```toml
name = "shop"
debug = true
hosts = []

[db]
host = "db.prod.internal"
port = 6543
password = "**********"
```

```python
print(template_text(Database))
```

<!-- output -->
```toml
# A template for Database, made by cfgcast. A key behind a '#' (#key) is required, a secret,
# or has no value by default: remove the '#' and give it a value. A '# ' with a space is a note.

# required: str
#host = ""

# Port
port = 5432

# required, secret: SecretStr
#password = ""
```

A key to fill in is `#key = value` (no space), a note `# text`; with its required keys filled in, the template loads.
[`to_dict`, dates and durations in each format, atomic writes, templates in TOML, YAML and
ini](https://csynodinos.github.io/cfgcast/writing/).

## What else

- [**A schema**](https://csynodinos.github.io/cfgcast/schemas/): types, dates and durations, lists and dictionaries
  of sections, `field(key, doc)`, keys that aren't Python names (or a function for them), inheritance, frozen.
- [**Loading**](https://csynodinos.github.io/cfgcast/loading/): layers, environment variables, `.env` files, secrets
  from files or a directory, a section of a bigger file, one file per item of a list, overrides, `sources_of`.
- [**When something is wrong**](https://csynodinos.github.io/cfgcast/errors/): the message and `errors()`, every
  kind of problem, secrets masked, ignored unknown keys and `ConfigWarning`, did you mean.
- [**Writing files and templates**](https://csynodinos.github.io/cfgcast/writing/): `write`, `to_text`, `to_dict`,
  `write_template` and `template_text`.
- [**Format details**](https://csynodinos.github.io/cfgcast/formats/): ini's sections and lists, YAML 1.2 booleans,
  TOML and null, and what isn't there yet.

## More

- [The documentation site](https://csynodinos.github.io/cfgcast/): this page, each topic in full, and the changelog.
- [CHANGELOG](https://github.com/CSynodinos/cfgcast/blob/main/CHANGELOG.md): what changed in each release.
- [enforced](https://pypi.org/project/enforced/): the validation underneath, usable on its own.
- MIT license.
