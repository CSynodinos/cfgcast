# Writing a file

Writing a configuration to a file, as text or as a dictionary, and a commented template of a schema.

## `write`

`write(app, file)` writes a configuration to a file, in any format:

<!-- file: app.toml -->
```toml
name = "shop"

[db]
host = "db.internal"
port = "5432"
password = "s3cret"
```

```python
from pathlib import Path
from enforced.data_types import Port, SecretStr
from cfgcast import Config, field, write

class Database(Config):
    host: str = field(doc = "name or address of the server")
    port: Port = 5432
    password: SecretStr

class App(Config):
    name: str
    db: Database
    debug: bool = False
    hosts: list[str] = field(default_factory = list)

app = App.load("app.toml", overrides = {"db": {"host": "db.prod"}})
write(app, "prod.yaml")
print(Path("prod.yaml").read_text())
```

<!-- output -->
```yaml
name: shop
db:
  host: db.prod
  port: 5432
  password: s3cret
debug: false
hosts: []
```

- **`write` writes the configuration it is given.** For other values, make a configuration that has them, checked
  as every one is: `App.load("app.toml", overrides = {"db": {"host": "db.prod"}})` as above (see [Overrides for
  one run](loading.md#overrides-for-one-run)), `dataclasses.replace(app, debug = True)`, or `App.from_dict(...)`.
- **Any configuration, any format**: load YAML, write ini. The format comes from the suffix (`.json`, `.toml`,
  `.ini` / `.cfg`, `.yaml` / `.yml`, in any case), or from `cfg_type`: `write(app, "settings.conf", "toml")`.
  YAML needs PyYAML (`cfgcast[yaml]`).
- **Every key is written**, also one equal to its default. The file then means the same even if a default in the
  code changes later, so a run can be repeated from its file.
- **A `SecretStr` is written as its real text**: a configuration file is where secrets belong.
- **The comments and the layout** of the file it was loaded from are not kept: `write` writes values, it doesn't
  edit a file.
- **Keys** are written as the file has them (`max-size`, see [Keys that aren't Python
  names](schemas.md#keys-that-arent-python-names)), so the file loads back.

### What each value becomes

Everything written loads back as the same value:

- **Dates and times**: TOML's own date and time literals; in YAML a bare date or timestamp, and a time as text;
  ISO 8601 text in JSON and ini (`2026-10-17T12:00:00+00:00`). TOML has no time with an offset, so such a time is
  quoted text there.
- **Durations** are text in the short form in every format (`1h30m`, `500ms`, `-5m`, `0s`), exact to the
  microsecond.
- **A path, a `Decimal`, a `UUID`** are text, and **an enum** is its value.
- **A `dict` key that isn't text** (a number, a date, an enum) is written as text and converted back on loading
  (`dict[int, str]`).
- **A `None`** is `null` in JSON and YAML. TOML and ini have no null: there it is left out, which is refused
  where loading wouldn't give `None` back (see [TOML](formats.md#toml)).

```python
from datetime import date, timedelta
from cfgcast import to_text

class Job(Config):
    starts: date = date(2026, 10, 17)
    every: timedelta = timedelta(hours = 1, minutes = 30)
    by_day: dict[int, str] = field(default_factory = lambda: {1: "monday"})

print(to_text(Job(), "toml"))
```

<!-- output -->
```toml
starts = 2026-10-17
every = "1h30m"

[by_day]
1 = "monday"
```

### What a format can't hold

What a format can't hold is refused with a `ValueError` that names the key, never the value, before the file is
opened: a NaN or an infinity in JSON, a `None` that TOML or ini can't write (see [TOML](formats.md#toml)), and
what ini can't hold (see [ini](formats.md#ini)).

### Whole or not at all

**A file is written whole or not at all**, even if the disk fills up halfway: the whole text is made before the
file is opened, written to a temporary file next to the target, which then takes its place (`os.replace`).

- An existing file keeps its permission bits (not its owner, ACLs or extended attributes). A new file is made
  with the usual permissions (`0o666` through the umask), not readable by its owner only.
- A symbolic link stays a link, and the file it points to is replaced. A hard link is broken.
- The directory must be writable, not only the file. A directory is refused (`IsADirectoryError`).
- The file is synced to the disk before it takes its place, and the directory after it (not on Windows, which
  can't open a directory), so the new file survives a power cut.

## As text, and as a dictionary

```python
import json
from cfgcast import to_dict, to_text

print(to_text(app))                     # JSON; to_text(app, "yaml") for another format
print(json.dumps(to_dict(app, plain = True)))   # for a log, a response, a database column
```

<!-- output -->
```text
{
  "name": "shop",
  "db": {
    "host": "db.prod",
    "port": 5432,
    "password": "**********"
  },
  "debug": false,
  "hosts": []
}

{"name": "shop", "db": {"host": "db.prod", "port": 5432, "password": "**********"}, "debug": false, "hosts": []}
```

- **`to_text(app, cfg_type = "json")`** is the text `write` would write, with one difference: **a `SecretStr` is
  `**********`** unless you pass `reveal_secrets = True`. Text gets printed, logged and sent; a file is where
  secrets belong.
- **`to_dict(app)`** gives the values as they are, with sections as nested dictionaries and keys as the file has
  them. Secrets stay `SecretStr` (masked when printed), and lists and dictionaries are copies.
  `App.from_dict(to_dict(app)) == app`.
- **`to_dict(app, plain = True)`** gives only what JSON can hold: a path, a `Decimal`, a `UUID`, a date, a time
  and a duration (`1h30m`) as text, an enum as its value, and a `SecretStr` as the mask (`reveal_secrets = True`
  for its text).
- JSON has no NaN or infinity, so the JSON writer (`write`, `to_text`) refuses them and names the key.

```python
>>> to_dict(app)
{'name': 'shop', 'db': {'host': 'db.prod', 'port': Port(5432), 'password': SecretStr('**********')}, 'debug': False, 'hosts': []}
```

**Don't `json.dumps(to_dict(app))`**: it fails on a `Path` or a `datetime`, and where it doesn't fail, it writes a
`SecretStr`'s real text (`json` reads a `str` subclass by its characters):

```python
>>> json.dumps(to_dict(app))
'{"name": "shop", "db": {"host": "db.prod", "port": 5432, "password": "s3cret"}, "debug": false, "hosts": []}'
```

## A template

`write_template(App, file)` writes a commented template of a schema, with every key, its default, its type and
its `doc` (see [`field`](schemas.md#field-a-key-and-a-doc)): TOML, YAML or ini. `template_text(App)` is the same
template as text (TOML unless told), as `to_text` is to `write`: for a `--print-template` option or a page of
documentation.

```python
from cfgcast import template_text, write_template

write_template(App, "template.toml")        # the format from the suffix, or cfg_type
print(template_text(App))                   # template_text(App, "yaml") for another format
```

<!-- output -->
```toml
# A template for App, made by cfgcast. A key behind a '#' (#key) is required, a secret,
# or has no value by default: remove the '#' and give it a value. A '# ' with a space is a note.

# required: str
#name = ""

debug = false

# list[str]
hosts = []

[db]

# name or address of the server
# required: str
#host = ""

# Port
port = 5432

# required, secret: SecretStr
#password = ""
```

- **A key with a default is written with it.** A key that is required, `None` by default or a secret is commented
  out, with a placeholder of the right kind that loads once the `#` is taken off. **A `SecretStr` default is never
  written.**
- **`#key = value`** (no space) is a key to fill in, **`# text`** (with a space) is a note. People and programs can
  tell them apart.
- **Above each key**: its `doc`, whether it is `required` or a `secret`, and its type where that says more than
  the value (`Port`, `Literal['dev', 'prod']`, an enum with its values: `Mode ('fast', 'slow')`).
- **With its required keys filled in, the template loads and gives the defaults.**

### Placeholders

| type | placeholder |
|---|---|
| text, a `SecretStr` | `""` (`''` in YAML, nothing after the `=` in ini) |
| a number | `0` (`0.0` for a `float`) |
| `bool` | `false` |
| an enum, a `Literal` | its first value |
| a duration | `"0s"` |
| a date, a time | `1970-01-01`, `00:00:00` |
| `Decimal` | `"0"` |
| `UUID` | the zero UUID, `"00000000-0000-0000-0000-000000000000"` |
| a list | `#names = []` in TOML, `#names =` in ini, `#names: []` in YAML |
| a dictionary | `#[names]` in TOML and ini, `#names: {}` in YAML |

An empty dictionary default is written as such: `[names]` in TOML and ini, `names: {}` in YAML.

### Sections

- **A section that is `None` by default** is commented out with its keys (`#[tls]`).
- **A list or dictionary of sections** gets one commented-out item to copy: `#[[servers]]` and
  `#[by_region.name]` in TOML; in YAML a `#-` item, or `#- {}` where the section has no keys. In ini, a comment
  says that it can't hold a list of sections (a dictionary of sections it can: `#[by_region.name]`).
- **In YAML**, a section with nothing active below it is written as `db:` with its keys commented out; loading
  reads that as an empty section.

### What is refused

- **JSON** is refused with a `ValueError`, since it has no comments, and a template says in them which keys are
  required.
- **An existing file is kept** (`FileExistsError`) unless you pass `overwrite = True`: a template written over a
  real configuration would lose it. The name is taken with an exclusive create, so even a file made a moment
  before is kept; if the template then can't be written, the empty file it made is removed.
- Like `write`, the template is written whole or not at all.

```python
try:
    write_template(App, "app.toml")
except FileExistsError as error:
    print(error)
try:
    template_text(App, "json")
except ValueError as error:
    print(error)
```

<!-- output -->
```text
app.toml exists: a template written over a configuration would lose it (overwrite = True to replace it)
a template can't be JSON: JSON has no comments, and a template says in them which keys are required (use TOML, YAML or ini)
```
