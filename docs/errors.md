# When something is wrong

What `load` raises when a file is wrong, what the error holds, the warning for ignored keys, and the colours.

## Every problem at once

`App.load` raises one `ConfigError` with every problem of the file, each with its line and key path:

<!-- file: bad.toml -->
```toml
name = "shop"
debgu = true

[db]
host = "db.internal"
port = 0
password = ["oops"]
```

```python
from enforced.data_types import Port, SecretStr
from cfgcast import Config, ConfigError, field

class Database(Config):
    host: str
    port: Port = 5432
    password: SecretStr

class Server(Config):
    host: str
    port: Port = 8080

class App(Config):
    name: str
    db: Database
    debug: bool = False
    hosts: list[str] = field(default_factory = list)
    servers: list[Server] = field(default_factory = list)

app = App.load("bad.toml")
```

<!-- output -->
```text
ConfigError: 3 problems in bad.toml for App:
    bad.toml:2: debgu: key not in the schema (did you mean 'debug'?)
    bad.toml:6: db.port: invalid 'Port': must be between 1 and 65535
    bad.toml:7: db.password: expected type: 'enforced.data_types.SecretStr', got type 'list'
```

- Each problem starts with `file:line`, which an editor or a terminal opens with a click.
- **A wrong line is worse than none**: where the line can't be found, it is left out. A missing key gets the
  line of the section it belongs in.
- A key path is written as in Python: `db.port`, `servers[2].port`, `by_region.eu.host`.
- `ConfigError` is both an `enforced.InvalidDataError` and a `ValueError`: catch whichever you already do.

### Several files, and the environment

When a configuration is loaded from [several files](loading.md#several-files-in-layers), [environment
variables](loading.md#environment-variables) or [overrides](loading.md#overrides-for-one-run), each problem starts
with where its value came from:

<!-- file: base.toml -->
```toml
name = "shop"

[db]
host = "db.internal"
password = "s3cret"

[[servers]]
host = "a.internal"

[[servers]]
host = "b.internal"
port = 0
```

<!-- file: prod.toml -->
```toml
debgu = true
```

```python
app = App.load(["base.toml", "prod.toml"], env_prefix = "APP_", env = {"APP_DB__PORT": "high"})
```

<!-- output -->
```text
ConfigError: 3 problems in base.toml, prod.toml, APP_* for App:
    APP_DB__PORT: db.port: expected type: 'enforced.data_types.Port', got type 'str'
    base.toml:12: servers[1].port: invalid 'Port': must be between 1 and 65535
    prod.toml:1: debgu: key not in the schema (did you mean 'debug'?)
```

An unknown key names the file that has it, and a missing key the last file. `error.files` is the tuple of
sources, and `error.file` the same as one text:

```python
try:
    App.load(["base.toml", "prod.toml"], env_prefix = "APP_", env = {"APP_DB__PORT": "high"})
except ConfigError as caught:
    error = caught

print(error.files)
print(error.file)
```

<!-- output -->
```text
('base.toml', 'prod.toml', 'APP_*')
base.toml, prod.toml, APP_*
```

## The problems as data

`errors()` gives the same problems as data, in enforced's (and pydantic's) shape, for a log or an API response:

```python
try:
    App.load("bad.toml")
except ConfigError as caught:
    error = caught
```

```python
>>> error.errors(include_context = False)
[{'type': 'unknown', 'loc': ['bad.toml', 'debgu'], 'msg': "key not in the schema (did you mean 'debug'?)"},
 {'type': 'invalid', 'loc': ['bad.toml', 'db', 'port'], 'msg': "invalid 'Port': must be between 1 and 65535", 'input': 0},
 {'type': 'type', 'loc': ['bad.toml', 'db', 'password'], 'msg': "expected type: 'enforced.data_types.SecretStr', got type 'list'", 'input': '**********'}]
>>> error.errors()[1]["ctx"]["line"]
6
```

`error.json()` is the same as JSON text, with the same options (`include_input = False` leaves the values out,
`include_context = False` the `ctx`), and `indent`.

- **`loc`** is the source (the file, or the variable a value came from), then the key path:
  `["app.toml", "servers", 2, "port"]` for a list item, written `servers[2].port` in the message.
- **The line** is in `ctx["line"]`, not in `loc`, and only where it is known.
- **`type`** is one of:

| type | | `input` |
|---|---|---|
| `unknown` | a key the schema doesn't name | never: nothing says its value isn't a secret |
| `missing` | a required key that no source gives | none |
| `section` | something other than a section where one belongs | never: what stands in a section's place may hold its secrets |
| `post_init` | an exception raised by a `__post_init__` ([below](#problems-of-a-__post_init__)) | none |
| `type`, `invalid`, `length` ... | enforced's own: a value of the wrong type, or one its type refuses | the value, masked for a secret |

## Did you mean

An unknown key says which key you may have meant:

- **A field's Python name**, where the file has another key for that field (with `keys = "kebab-case"` or
  `field(key = ...)`, see [Keys that aren't Python names](schemas.md#keys-that-arent-python-names)): `the key of
  this field is 'max-size'`.
- Else **a near miss by spelling**: the key of the same level, not in the file already, that it is nearest to,
  case ignored (`prot` for `port`, `Debug` for `debug`): `did you mean 'port'?`. Nothing is suggested where no key
  is near.

<!-- file: pool.toml -->
```toml
max_size = 20
timout = 5
```

```python
class Pool(Config, keys = "kebab-case"):
    max_size: int = 10
    timeout: int = 30

pool = Pool.load("pool.toml")
```

<!-- output -->
```text
ConfigError: 2 problems in pool.toml for Pool:
    pool.toml:1: max_size: key not in the schema (the key of this field is 'max-size')
    pool.toml:2: timout: key not in the schema (did you mean 'timeout'?)
```

The suggested key is in `ctx["suggestion"]`. Only keys are named, never a value. [Overrides](loading.md#overrides-for-one-run)
get suggestions the same way; an environment variable that names no field is still ignored.

## Secrets are never shown

The input of a field whose type has a `SecretStr` anywhere in it (`SecretStr | None`, `list[SecretStr]` ...) is
`**********` in `errors()`, and no message holds a value at all. In the example above, `db.password` is reported
with `'input': '**********'`.

- An **unknown key** has no `input`, since nothing says its value isn't a secret, and neither has a `section`
  problem.
- **A warning** names keys, never values.
- **cfgcast can only mask what it knows is a secret.** Keep secrets out of the messages of your own exceptions
  anyway (see the next section).

## Problems of a `__post_init__`

An exception raised by a `__post_init__` is a problem like any other (type `post_init`), gathered with the rest of
the file's problems:

<!-- file: cluster.toml -->
```toml
name = "shop"

[db]
host = "db.internal"
replica = "db.internal"
password = "s3cret"
```

```python
class Replicated(Config):
    host: str
    replica: str
    password: SecretStr

    def __post_init__(self) -> None:
        if self.replica == self.host:
            raise ValueError("replica is the host itself")
        if len(self.password) < 8:
            raise ValueError(f"the password {self.password.get_secret_value()!r} is too short")

class Cluster(Config):
    name: str
    db: Replicated

cluster = Cluster.load("cluster.toml")
```

<!-- output -->
```text
ConfigError: 1 problem in cluster.toml for Cluster:
    cluster.toml:3: db: ValueError: replica is the host itself
```

- Its `loc` is the section whose `__post_init__` raised (here `db`), and it has no `input`.
- The first such exception is the `ConfigError`'s `__cause__`, so a traceback shows where it was raised.
- **If the exception's text holds the text of one of that section's secrets, all of it is left out**, and the
  exception is not kept as the cause (a traceback would print it). Masking only the secret's own letters would
  still give it away: what is around the mask tells a short secret.

<!-- file: short.toml -->
```toml
name = "shop"

[db]
host = "db.internal"
replica = "db-2.internal"
password = "s3cret"
```

```python
try:
    Cluster.load("short.toml")
except ConfigError as caught:
    print(caught)
    print(caught.__cause__)
```

<!-- output -->
```text
1 problem in short.toml for Cluster:
    short.toml:3: db: ValueError: (its text is left out: it holds a secret)
None
```

cfgcast only knows the secrets of the section that raised, so keep secrets out of exception messages anyway.

## Built or changed in code

A configuration built or changed in code is checked as a file is, and raises a `ConfigError` too:
`App(name = 1)`, or `app.name = 1` on a class with `frozen = False`.

```python
db = Database(host = "db.internal", password = 1234)
```

<!-- output -->
```text
ConfigError: 1 problem in Database:
    password: expected type: 'enforced.data_types.SecretStr', got type 'int'
```

- There is no file: `error.file` is `None`, `error.files` is `()`, and `loc` starts with the field (`["password"]`).
- Secrets are masked the same way: in `errors()`, in `error.problems` (enforced's `Problem`s: the one of a
  secret field has `**********` as its `value`), and in the error pickled.

```python
>>> try:
...     Database(host = "db.internal", password = 1234)
... except ConfigError as caught:
...     error = caught
>>> error.file, error.files
(None, ())
>>> error.errors()[0]["loc"], error.errors()[0]["input"]
(['password'], '**********')
>>> error.problems[0].value
'**********'
```

## Ignored unknown keys

`strict = False` ignores the keys a schema doesn't name, in the class it is set on and in every section below it,
strict ones included. A section can loosen itself under a strict class, but can't tighten what is above it. The
ignored keys are named in one `ConfigWarning`, so that a typo doesn't quietly leave you on a default:

<!-- file: new.toml -->
```toml
name = "shop"

[db]
host = "db.internal"
prot = 5433

[monitoring]
random_flag = true
```

```python
class Monitoring(Config):
    url: str = ""

class Lenient(Config, strict = False):
    name: str
    db: Database
    monitoring: Monitoring = field(default_factory = Monitoring)
```

After the class's name comes where the class is written, as `path:line`, which an editor opens with a click. It
is left out where Python can't tell, as for a class made in a REPL, with `type()`, or on this page (so the output
further down has none). For a class in `config.py`:

```text
ConfigWarning: 2 unknown keys ignored in new.toml for App (/home/me/shop/config.py:12):
    -> new.toml:5: db.prot (did you mean 'port'?)
    -> new.toml:8: monitoring.random_flag
```

`new.toml` has no password, so loading it with `Lenient` gives the warning, then the `ConfigError` (the
warning comes first: a `prot` ignored explains a `port` missing):

```python
lenient = Lenient.load("new.toml")
```

<!-- output -->
```text
ConfigWarning: 2 unknown keys ignored in new.toml for Lenient:
    -> new.toml:5: db.prot (did you mean 'port'?)
    -> new.toml:8: monitoring.random_flag
ConfigError: 1 problem in new.toml for Lenient:
    new.toml:3: db.password: missing key
```

- It names keys, never values. `warning.errors()` lists them in the shape of `ConfigError.errors()`, without
  `input`.
- It points at the line that called `load` or `from_dict`, not at cfgcast's own code.
- To leave it out: `warnings.filterwarnings("ignore", category = ConfigWarning)`.
- To make it an error in CI: `pytest -W error::cfgcast.ConfigWarning`, or
  `warnings.filterwarnings("error", category = ConfigWarning)` in your code. `python -W` can't name it,
  because Python reads that option before it can import an installed package.

```python
import warnings
from cfgcast import ConfigWarning

warnings.filterwarnings("error", category = ConfigWarning)
lenient = Lenient.load("new.toml")
```

<!-- output -->
```text
ConfigWarning: 2 unknown keys ignored in new.toml for Lenient:
    -> new.toml:5: db.prot (did you mean 'port'?)
    -> new.toml:8: monitoring.random_flag
```

## A frozen configuration

A configuration is frozen unless its class says `frozen = False` (see [Frozen](schemas.md#frozen)). Assigning to
it, or deleting an attribute, raises a `FrozenConfigError`, which names the class and the key, never the value:

```python
app = App.from_dict({"name": "shop", "db": {"host": "db.internal", "password": "s3cret"}})
app.db.password = "new"
```

<!-- output -->
```text
FrozenConfigError: Database is frozen: db.password can't be assigned (dataclasses.replace makes a changed copy; frozen = False on the class allows it)
```

- It is a `dataclasses.FrozenInstanceError`, and so an `AttributeError`: code that catches either still catches
  it. It is not a `ConfigError`: that is wrong data, this a mistake in the code.
- A section of a loaded configuration gives its full key path (`db.password`, `servers[1].port`); one made in
  code gives just its key.
- `dataclasses.replace(app, debug = True)` makes a changed copy, checked like any other construction.

## A file that isn't valid

A file that isn't valid in its format raises what its parser raises: `json.JSONDecodeError`,
`tomllib.TOMLDecodeError` or `yaml.YAMLError`. A missing file raises `FileNotFoundError`.

The text of the file that the error holds (`doc`) has every character but the line breaks blanked: the line and
column are right, and the error holds none of your values.

<!-- file: broken.json -->
```json
{"name": "shop",
 "db": {"password": "s3cret" "host": "db.internal"}}
```

```python
import json

try:
    App.load("broken.json")
except json.JSONDecodeError as caught:
    print(caught)
    print(repr(caught.doc))
```

<!-- output -->
```text
Expecting ',' delimiter: line 2 column 30 (char 46)
'                \n                                                    \n'
```

An ini file that doesn't parse is a `ValueError` that names the file and the line, never the line's text: a line
typed without its `=` may be a secret.

<!-- file: broken.ini -->
```ini
[DEFAULT]
name = shop
s3cret
```

```python
app = App.load("broken.ini")
```

<!-- output -->
```text
ValueError: broken.ini:3: not a key = value line, a [section] header or a comment
```

A file nested deeper than its parser can go is a `ValueError` too, not a `RecursionError`:

```python
from pathlib import Path

Path("deep.toml").write_text("name = " + "[" * 1000 + "]" * 1000 + "\n")
app = App.load("deep.toml")
```

<!-- output -->
```text
ValueError: deep.toml: nested too deeply to be read
```

(How deep JSON goes depends on the machine's stack: one reads 100 000 levels, another stops sooner.)

## Colours

With `pip install "cfgcast[colour]"` (clitint), a `ConfigWarning` and the message of a `FrozenConfigError` are
coloured on a terminal. A `ConfigError`'s message is always plain text, so a log gets the same text a terminal
does. Without clitint, everything is plain.

clitint's switches apply: `CLITINT_COLOURS_OFF=1` or `NO_COLOR` in the environment, or from code:

<!-- no-run -->
```python
from cfgcast import turn_colours_off, turn_colours_on

turn_colours_off()          # plain text from now on
turn_colours_on()           # colours again
```

Both do nothing without clitint.
