# Format details

What cfgcast adds to ini, YAML and TOML so that each holds a configuration, and what isn't there yet.

JSON needs nothing of the kind: its top level must be an object, and it has no NaN or infinity to write. Which
suffix is which format: [Loading](loading.md#loading).

## ini

ini has only one level of sections and only text values, so cfgcast adds three rules:

<!-- file: app.ini -->
```ini
; the top-level keys
[DEFAULT]
name = shop
; a list: split on commas, because hosts is a list[str]
hosts = a.example.com, b.example.com

[db]
host = db.internal

; a dotted section is nesting: pool inside db
[db.pool]
size = 10
```

```python
from cfgcast import Config, field

class Pool(Config):
    size: int = 5

class Database(Config):
    host: str
    pool: Pool = field(default_factory = Pool)

class App(Config):
    name: str
    hosts: list[str] = field(default_factory = list)
    db: Database

print(App.load("app.ini"))
```

<!-- output -->
```text
App(name='shop', hosts=['a.example.com', 'b.example.com'], db=Database(host='db.internal', pool=Pool(size=10)))
```

- **`[DEFAULT]` holds the top-level keys**, because ini allows no key outside a section. Unlike Python's
  `configparser`, its keys are *not* copied into the other sections.
- **A dotted section is nesting**: `[db.pool]` is the section `pool` inside `db`. A dictionary of sections is
  written the same way: `[by_region.eu]`.
- **Lists** are comma-separated, but only where the field is a `list[...]` (or a tuple or a set); elsewhere a
  comma is part of the text. `hosts =` is an empty list, and an item can't hold a comma.
- **Every value is text**: `true`, `5432` and `2.5` are converted like any other value.
- `%` is just a `%` (no interpolation), and keys keep their case.
- **A comment is a line of its own**, starting with `;` or `#`. After a value, `; ...` is part of the value.
- A key written twice in one section, or a section written twice, is an error that names the file and the line.

ini can't hold a line break in a value, spaces around a value, a comma in an item of a list, a list whose only
item is empty text, a list of sections (an empty one too), or a line break in the name of a section (a key of a
dictionary of sections). Writing one of these is a `ValueError` that names the key; so is loading an ini file
that gives text to a `list[Server]` field (it names the field, and nothing is split). Use another format for such
data.

```python
from cfgcast import to_text

class Server(Config):
    host: str

class Fleet(Config):
    servers: list[Server] = field(default_factory = list)

print(to_text(Fleet(), "ini"))
```

<!-- output -->
```text
ValueError: servers: ini can't hold a list of sections: use JSON, TOML or YAML for this configuration
```

## YAML

YAML is read with **YAML 1.2 booleans**: only `true` and `false` are booleans. In YAML 1.1, which PyYAML follows,
`no`, `yes`, `on` and `off` are booleans too, so `country: no` (Norway) would become `False`. Here it stays `"no"`,
and a `bool` field still takes `yes` and `on` through conversion:

<!-- file: shop.yaml -->
```yaml
country: no
debug: yes
since: 2026-10-17
db:
  # host: db.internal
```

```python
from datetime import datetime

class Db(Config):
    host: str = "localhost"

class Shop(Config):
    country: str
    debug: bool
    since: datetime
    db: Db

print(Shop.load("shop.yaml"))
```

<!-- output -->
```text
Shop(country='no', debug=True, since=datetime.datetime(2026, 10, 17, 0, 0), db=Db(host='localhost'))
```

- **`db:` with every key below it commented out** is null to YAML; cfgcast reads it as an empty section, which
  takes its defaults (unless the field is `| None`, where null is `None`).
- **An unquoted `2026-10-17` is a date**, and a `datetime` field takes it as that day's midnight.
- **When writing** (which needs PyYAML too), any string that a YAML 1.1 or 1.2 reader would take for something
  else (`no`, `y`, `08`, `1e3`, `null`, `~`, `=` ...) is quoted, and so is one with a character that isn't
  printable (double-quoted, as an escape).

```python
class Words(Config):
    words: list[str]

print(to_text(Words(words = ["no", "08", "1e3", "null", "plain"]), "yaml"))
```

<!-- output -->
```yaml
words:
  - 'no'
  - '08'
  - '1e3'
  - 'null'
  - plain
```

## TOML

TOML has no null: a `None` is left out when writing, and loading the file gives the field its default. So a
`None` is written only where that default is `None`. One in a field without a default (`port: int | None`), or
with another default, would not load back as it was: writing it is a `ValueError` that names the key, in TOML
and ini both (JSON and YAML write `null`).

```python
class Limits(Config):
    port: int | None = 8080

print(to_text(Limits(port = None), "toml"))
```

<!-- output -->
```text
ValueError: port: TOML has no null, so a None is left out of the file, and loading would give its default: write JSON or YAML, or give the field a default of None
```

A section whose every value is `None` is written as an empty table (`[db]`), so it is there when the file is
loaded.

## Not yet

- Renamed keys (reading the old key too, with a warning).
- A union of a section and something else (`db: Database | str`).
- A JSON Schema of a configuration.
