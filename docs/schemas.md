# Writing a schema

A configuration is a class below `Config`: its fields, their types, sections, keys, inheritance and freezing.

## Writing a schema

A schema is a class below `Config`. Each annotated attribute is a key, its type says what the value must
be, and a default makes the key optional. Options are given as class keywords:

```python
from enforced.data_types import Port
from cfgcast import Config, field

class Tls(Config):
    cert: str
    key: str

class Server(Config):
    host: str = "0.0.0.0"
    port: Port = 8080
    workers: int = 4
    tags: list[str] = field(default_factory = list)   # a mutable default needs default_factory
    tls: Tls | None = None                            # an optional section

class Lenient(Config, strict = False, frozen = False):
    ...
```

| option | default | |
|---|---|---|
| `strict` | `True` | Refuse keys the schema doesn't name. `False` ignores them (with a warning) in this class and every section below it: useful for an older program reading a newer file. See [Ignored unknown keys](errors.md#ignored-unknown-keys). |
| `frozen` | `True` | A configuration can't be changed after it is made. See [Frozen](#frozen). |
| `env_prefix` | `None` | Read environment variables with this prefix whenever the class is loaded. See [Environment variables](loading.md#environment-variables). |
| `keys` | `None` | `"kebab-case"` makes a field `max_size` the key `max-size`; a function (`str -> str`) gives each field's key. See [Keys that aren't Python names](#keys-that-arent-python-names). |
| `env_file` | `None` | One `.env` file, or a list of them, read at every load (it needs `env_prefix`). See [A `.env` file](loading.md#a-env-file). |
| `secrets_dir` | `None` | A directory of secrets, one file per key, read at every load. See [A directory of secrets](loading.md#a-directory-of-secrets). |

Two things are always on:

- **Values are converted**, the way enforced's `coerce` does it: `"8080"` becomes `8080` for an `int`, `"true"`
  and `"yes"` become `True` for a `bool`, `"2026-10-17"` becomes a `date`, and a `date` given for a
  `datetime` is its midnight. An `int` is never turned into a `str`: `name = 1` is reported, because you
  probably meant `"1"`. [Dates and durations](#dates-and-durations) has the rules for those two.
- **Every item is checked**: each item of a `list[Port]`, each value of a `dict[str, float]`.

Any type enforced can check works in a schema: `Literal["DEBUG", "INFO"]`, `Annotated[int, lambda v: v > 0]`,
enums, `Path`, `Decimal`, `datetime`, and enforced's validated types (`Port`, `Url`, `Email`, `SecretStr`,
`PhoneNumber`, `Probability` ...).

A field whose type is another configuration is a **section**: a table in TOML, a nested object in JSON and
YAML, a `[section]` in ini. A plain `@dataclass` works as a section too, and its values are checked and
converted the same way.

A section that is empty in the file (YAML `db:` with nothing below it, or a null) counts as an empty section:
its defaults are taken and its required keys reported. Where the field is `| None`, a null means `None`.

Sections can be defined in any order. On Python 3.13, quote the name of a section that is defined further
down (`db: "Database"`), because 3.13 evaluates annotations at the class statement. From 3.14 either form
works.

### Dates and durations

```python
from datetime import date, timedelta

class Job(Config):
    starts: date
    every: timedelta = timedelta(hours = 1)
    retries: list[timedelta] = field(default_factory = list)
```

<!-- file: job.toml -->
```toml
starts = 2026-10-17
every = "1h30m"
retries = ["500ms", "2s", "1m"]
```

```python
>>> job = Job.load("job.toml")
>>> job.every
datetime.timedelta(seconds=5400)
>>> job.retries
[datetime.timedelta(microseconds=500000), datetime.timedelta(seconds=2), datetime.timedelta(seconds=60)]
```

- **A duration is text with a unit**: `500ms`, `30s`, `5m`, `2h`, `1d`, `1w`, combined (`1h30m`, `1h 30m`),
  with a fraction (`1.5h`) or a sign (`-5m`). The units are `w`, `d`, `h`, `m`, `s`, `ms` and `us`, lower case,
  largest first and each once (`30m1h` is refused). ISO 8601 (`PT30S`, `P1DT2H`, `P2W`) and what
  `str(timedelta)` writes (`0:00:30`, `1 day, 2:03:04`) work too.
- **A number is refused** (`timeout = 30`): seconds or milliseconds would be a guess, so the message says
  `write it with a unit: "30s", "5m"`. So are years and months (`P1Y`, `P2M`), which have no fixed length,
  and anything finer than a microsecond: nothing is rounded.
- **A `date` field takes a day, not a moment.** A TOML or YAML timestamp at midnight (`2026-10-17T00:00:00`)
  is its day. One with a time (`15:30`) or a time zone is a problem: `has a time (15:30:00): a date field
  takes a day`. Write `date | datetime` where both are meant.

A number for a duration, as reported:

```python
Job.from_dict({"starts": "2026-10-17", "every": 30})
```

<!-- output -->
```text
ConfigError: 1 problem in <dict> for Job:
    every: invalid 'timedelta': write it with a unit: "30s", "5m"
```

These rules are enforced's (0.2.0 and later).

### Lists and dictionaries of sections

```python
class Fleet(Config):
    servers: list[Server]              # [[servers]] in TOML; a list of objects in JSON and YAML
    by_region: dict[str, Server]       # [by_region.eu] in TOML and ini; {"eu": {...}} in JSON and YAML
```

<!-- file: fleet.toml -->
```toml
[[servers]]
host = "10.0.0.1"

[[servers]]
host = "10.0.0.2"
port = 9090

[by_region.eu]
host = "eu.example.com"
```

```python
>>> fleet = Fleet.load("fleet.toml")
>>> fleet.servers[1].port
Port(9090)
>>> fleet.by_region["eu"].host
'eu.example.com'
```

`list[X]`, `tuple[X, ...]` and `dict[str, X]` of a configuration `X` are built item by item, and each item
is checked like any section, unknown and missing keys included. A problem says which item it is in:
`servers[2].port`, `by_region.eu.host`. ini can hold a dictionary of sections but not a list of them
(see [ini](formats.md#ini)).

### `field`: a key and a doc

`cfgcast.field` is `dataclasses.field` (`default`, `default_factory`, `init` ...) with two more options.
`dataclasses.field` still works; you need this one only for these two.

```python
from cfgcast import Config, field

class Pool(Config):
    max_size: int = field(default = 10, key = "max-size", doc = "connections at most")
    class_: str = field(default = "small", key = "class")
```

| option | |
|---|---|
| `key` | the field's key in a file, where it differs from the field's name |
| `doc` | a line about the field, written above its key by [`write_template`](writing.md#a-template) |

### Keys that aren't Python names

Keys like `max-size`, `log-level` or `class` are common in TOML and YAML, but can't be Python names. Give
the key of one field with `field(key = "max-size")`, or the keys of a whole class:

```python
class Pool(Config, keys = "kebab-case"):    # max_size is the key max-size, class_ is class
    max_size: int = 10
    class_: str = "small"
```

```python
>>> Pool.from_dict({"max-size": 20, "class": "large"})
Pool(max_size=20, class_='large')
```

- **The key is what the file has**, and everything to do with files uses it: unknown and missing keys,
  `loc` and messages, `write`, `to_dict` and `from_dict` (so `App.from_dict(to_dict(app)) == app`). The
  attribute keeps its Python name: `pool.max_size`.
- **The field's Python name is not a key**: `max_size = 10` in a file is an unknown key, and the message says
  which key to write: `pool.max_size: key not in the schema (the key of this field is 'max-size')`. A near
  miss of a key gets a guess as any unknown key does (`max-siz`: `did you mean 'max-size'?`); see
  [Did you mean](errors.md#did-you-mean).
- `keys = "kebab-case"` applies to its own class; a section sets its own. A field's own `key` wins over it.
- `keys` can also be a function: see below.
- Environment variables can't hold a `-`, so `APP_POOL__MAX_SIZE` is `pool.max-size`.
- Two fields with the same key are refused with a `TypeError` when the class is defined
  (`App: the fields a and b have the same key 'a'`).

**`keys` can be a function** that takes a field's name and gives its key, for any other style:

```python
def camel(name: str) -> str:
    first, *rest = name.split("_")
    return first + "".join(part.title() for part in rest)

class CamelPool(Config, keys = camel):      # max_size is the key maxSize
    max_size: int = 10
```

It is asked once per field, when the class is defined (not for a field with its own `key`), and it must give
text that isn't empty: anything else, or an exception, is a `TypeError` that names the class and the field
(`CamelPool.max_size: keys = camel must give text that isn't empty, got ''`). It is inherited like
`"kebab-case"`.

### Inheritance

```python
class Database(Config):
    host: str
    port: Port = 5432

class App(Config, strict = False, env_prefix = "APP_"):
    name: str
    db: Database

class Prod(App):                       # a configuration too: App's fields, options and sections, and its own
    replicas: int = 3
    name: str = "shop"                 # redefined, here with a default
```

<!-- file: prod.toml -->
```toml
replicas = 5

[db]
host = "db.prod.internal"
```

```python
prod = Prod.load("prod.toml")          # a Prod: replicas 5, name "shop"
```

- **Fields are inherited** as in any dataclass, in order. A redefined field keeps its place and takes its
  new type or default. Every field is checked, inherited ones too.
- **`strict`, `env_prefix`, `keys`, `env_file` and `secrets_dir` are inherited.** A subclass can set its own
  (`class Plain(App, strict = True)`). `keys` also applies to the inherited fields.
- **`frozen` is set by each class, and must be the same down the line.** A subclass of a frozen class is
  frozen, and can't say `frozen = False`. A subclass of a class with `frozen = False` must say
  `frozen = False` too. Either mistake is a `TypeError` that says what to write
  (`Lab: frozen must be as Lenient's, False (class Lab(Lenient, frozen = False))`), and type checkers flag it.
- Two fields with the same key are refused, inherited ones included.
- No field can be named `load` or `from_dict`, the two methods every configuration has (a `TypeError`).
  The methods themselves can be overridden. `Config` itself is no configuration: `Config.load(...)` is a
  `TypeError`.

### Frozen

A configuration is frozen unless its class says `frozen = False`. Assigning to it or deleting an attribute
raises a `FrozenConfigError`, which names the class and the key, never the value:

```python
prod.db.host = "elsewhere"
```

<!-- output -->
```text
FrozenConfigError: Database is frozen: db.host can't be assigned (dataclasses.replace makes a changed copy; frozen = False on the class allows it)
```

- It is a `dataclasses.FrozenInstanceError`, and so an `AttributeError`: code that catches either still
  catches it.
- A section of a loaded configuration gives its full key path (`db.password`, `servers[1].port`); one made
  in code gives just its key.
- `dataclasses.replace` makes a changed copy, checked and converted like any other construction.
- With `frozen = False`, an assignment is checked too: a wrong value raises a `ConfigError`
  ([Built or changed in code](errors.md#built-or-changed-in-code)).

```python
import dataclasses

bigger = dataclasses.replace(prod, replicas = 10)
```
