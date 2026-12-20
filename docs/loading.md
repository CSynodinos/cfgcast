# Loading

Reading a configuration: one file or several in layers, the environment, `.env` files, secrets, a section of a bigger file, overrides, and where each value came from.

## Loading

The examples on this page load this schema:

```python
from enforced.data_types import Port, SecretStr
from cfgcast import Config, field

class Database(Config):
    host: str
    port: Port = 5432
    password: SecretStr

class App(Config):
    name: str
    db: Database
    debug: bool = False
    hosts: list[str] = field(default_factory = list)
```

<!-- file: app.toml -->
```toml
name = "shop"

[db]
host = "db.internal"
password = "s3cret"
```

```python
app = App.load("app.toml")
app = App.from_dict({"name": "shop", "db": {"host": "db.internal", "password": "s3cret"}})   # from a dictionary you already have
```

Both are methods of `Config`, so type checkers know that `App.load` returns an `App` and `Prod.load` a
`Prod`. Because of this, a field can't be named `load` or `from_dict`.

| format | suffixes | notes |
|---|---|---|
| JSON | `.json` | the top level must be an object |
| TOML | `.toml` | |
| ini | `.ini`, `.cfg` | see [ini](formats.md#ini) |
| YAML | `.yaml`, `.yml` | read with YAML 1.2 booleans; see [YAML](formats.md#yaml) |

The format comes from the suffix, in any case (`APP.JSON` is JSON). For any other file name, name the
format (without it, the load is a `ValueError` that lists the formats and suffixes):

<!-- file: settings.conf -->
```toml
name = "shop"

[db]
host = "db.internal"
password = "s3cret"
```

```python
app = App.load("settings.conf", "toml")       # or cfg_type = "toml"
```

A format named this way holds for every file of the load.

**When a file can't be read:**

- A file that isn't valid in its format raises what its parser raises (`json.JSONDecodeError`,
  `tomllib.TOMLDecodeError`, `yaml.YAMLError`), and a missing file `FileNotFoundError`. In the text of the
  file that the error holds (`doc`), every character but a line break is blanked: the line and column are
  right, and the error holds none of your values.
- An ini file that doesn't parse is a `ValueError` naming the file and the line, never the line's text
  (`app.ini:3: not a key = value line, a [section] header or a comment`): a line typed without its `=` may be
  a secret.
- A file nested deeper than its parser can go is a `ValueError` too (`app.toml: nested too deeply to be
  read`), not a `RecursionError`.

### Several files, in layers

<!-- file: base.toml -->
```toml
name = "shop"

[db]
host = "localhost"
password = "dev"
```

<!-- file: prod.yaml -->
```yaml
db:
  # the production database
  host: db.internal
```

```python
from cfgcast import optional

app = App.load(["base.toml", "prod.yaml", optional("local.toml")])
```

- **A later file wins.** Sections are merged key by key; any other value is replaced, **lists included**.
  A list is never appended to, because a later layer couldn't undo an append. Each file can be in its own
  format.
- **The result is checked once.** A key is missing only if no layer has it, so a layer doesn't need to be
  a whole configuration.
- **A problem names the file its value came from.** An unknown key names the file that has it, a missing
  key the last file.
- **Every file must exist**, unless it is marked with `optional`. An optional file that is there is read
  like any other, and its problems are reported. Only "nothing there" is skipped: a directory or a broken
  link in its place is an error.
- There is deliberately no `missing_ok` for the whole list: it would also skip a missing `base.toml`, and
  the program would run on defaults without anyone noticing.

### Environment variables

```python
app = App.load("app.toml", env_prefix = "APP_")      # APP_DB__PORT=9090 sets db.port
```

- The prefix is removed, `__` separates levels, and names match fields regardless of case: `APP_DB__PORT`,
  `app_db__port` and `APP_Db__Port` are all `db.port`.
- **Variables go over every file.**
- **A variable that names no field is ignored**, also under `strict` and without a warning: the
  environment holds variables set by other tools too (`APP_HOME`).
- Values are text, converted like any other value. A list field takes `a, b, c` (split on commas) or a
  JSON array (text starting with `[`); a dictionary field takes a JSON object (`{"eu": 1}`). Text that looks
  like JSON but isn't is a `ValueError` naming the variable, never its value.
- A variable can reach into a section (`APP_DB__PORT`), but not into an item of a list or dictionary of
  sections.
- A problem names the variable: `APP_DB__PORT: db.port: ...`.
- `env = {...}` replaces `os.environ`, for a test or a workflow; `env = {}` reads no variables. `env` is
  read only with a prefix: without one it is a `TypeError`. `env_prefix = ""` takes every variable that
  names a field.
- With no files (`[]`), the configuration comes from the environment alone:

```python
app = App.load([], env_prefix = "APP_", env = {
    "APP_NAME": "shop", "APP_DB__HOST": "db.internal", "APP_DB__PASSWORD": "s3cret",
    })
```

**The prefix can be set on the class**, so every load reads the variables without repeating it:

```python
class Service(App, env_prefix = "APP_"):      # App's fields, with a prefix
    pass

service = Service.load("app.toml")             # reads APP_* too
```

A prefix given to `load` wins over the class's. Only the class being loaded counts, not its sections', and
`from_dict` reads no variables.

### A `.env` file

<!-- file: .env -->
```text
# this machine's database
APP_DB__HOST=localhost
export APP_DB__PORT=6432
```

```python
app = App.load("app.toml", env_prefix = "APP_", env_file = ".env")     # or env_file = optional(".env")
```

- It is read with the prefix, like the environment, and needs one: `env_file` without `env_prefix` is a
  `TypeError`. It goes **over the files and under the environment**, so a variable set in the process
  wins. `os.environ` is never changed.
- One `KEY=VALUE` per line. Blank lines and `#` lines are skipped, and `export KEY=VALUE` is allowed. A value
  is bare (` #` starts a comment), `'single quoted'` (taken as written) or `"double quoted"` (with `\n`,
  `\t`, `\"` and `\\`, and it may span lines). There is no interpolation: `${HOME}` stays that text.
- A problem names the file and the line: `.env:12: db.port: ...`. A line that isn't `KEY=VALUE` is a
  `ValueError` with the file and line number, never the line's text (`.env:2: not a KEY=VALUE line`).
- **Several files** are read in order, a later one winning: `env_file = [".env", optional(".env.local")]`.
  Each is a source of its own, so a problem names `.env.local:3`.
- **The files can be set on the class**, like the prefix (which they need). A class below it has them too,
  unless it says its own; `env_file` given to `load` wins over the class's.

```python
class Local(App, env_prefix = "APP_", env_file = [".env", optional(".env.local")]):
    pass

local = Local.load("app.toml")
```

### Secrets from files

Docker, Compose and Kubernetes hand secrets over as files (`/run/secrets/...`). Point a variable at one by
adding `_FILE` to its name:

<!-- no-run -->
```bash
APP_DB__PASSWORD_FILE=/run/secrets/db_password
```

- If a variable ending in `_FILE` names no field, but would name one without the `_FILE`, that field gets
  the text of the file (UTF-8, one trailing line break removed). This works for any field, not only a
  `SecretStr`.
- A variable that names a field as it is stays that field: `APP_TLS__CERT_FILE` is `tls.cert_file` if the
  schema has that field.
- Setting both `APP_DB__PASSWORD` and `APP_DB__PASSWORD_FILE` is a `ValueError` naming both. A file that
  isn't there is a `FileNotFoundError` naming the variable. The file's text is never in a message.

### A directory of secrets

Where every secret is a file of one directory, name the directory instead of a variable per key:

```python
app = App.load("app.toml", secrets_dir = optional("/run/secrets"))     # or secrets_dir = "/run/secrets": it must be there

class Deployed(App, secrets_dir = "/run/secrets"):                     # or on the class, for every load
    pass
```

<!-- no-run -->
```text
/run/secrets/password        -> password
/run/secrets/db__password    -> db.password
```

- A file is named as an environment variable without its prefix: `__` separates levels, case is ignored,
  and `-` in a key is `_` (`db__max_size` is `db.max-size`). Its text is the value (UTF-8, one trailing line
  break removed), read as a variable's is (a list field takes `a, b, c` or a JSON array). This works for any
  field, not only a `SecretStr`.
- **A file that names no field is ignored**: the directory holds other things too (Kubernetes keeps
  `..data` there). A file that names a section is ignored too.
- **It goes over the files and under the `.env` files**: the files, then the secrets directory, then the
  `.env` files, then the environment.
- A problem names the file, never its text: `/run/secrets/db__port: db.port: ...`, and `sources_of` says
  `"db.password": "/run/secrets/db__password"`. A file that can't be read is the `OSError` of it, a
  directory where a key's file was expected an `IsADirectoryError`, text that isn't UTF-8 or two files for
  one key (`db__password` and `DB__PASSWORD`) a `ValueError`: each names the file, never what is in it.
- The directory must be there, unless it is marked `optional`. A class below one with `secrets_dir` has it
  too, unless it says its own; `secrets_dir` given to `load` wins over the class's.

### A section of a bigger file

<!-- file: pyproject.toml -->
```toml
[project]
name = "shop"
version = "1.0"

[tool.myapp]
name = "shop"

[tool.myapp.db]
host = "db.internal"
password = "s3cret"
```

```python
app = App.load("pyproject.toml", section = "tool.myapp")     # the table [tool.myapp]
```

- Separate levels with dots, or pass a list of keys where a key has a dot in it (`["tool", "my.app"]`). The
  rest of the file is ignored: it belongs to other tools.
- It applies to every file of a list, but not to environment variables, which name the schema's own keys
  (`APP_DB__PORT`, not `APP_TOOL__MYAPP__DB__PORT`).
- A problem keeps the full path, so you can find it in the file: `pyproject.toml:14: tool.myapp.db.port: ...`.
- A file without the section is a problem (`tool.myapp: missing section`), reported with every other
  problem of the load, including those of the files that do have it.

### One file per item of a list

A list (or tuple, or dictionary) of sections can be read from a file per item, a server per file:

```python
class Server(Config):
    host: str
    port: Port = 80

class Region(Config):
    zone: str

class Cluster(Config):
    name: str
    servers: list[Server]
    regions: dict[str, Region] = field(default_factory = dict)
```

<!-- file: cluster.toml -->
```toml
name = "shop"
```

<!-- file: servers/a.toml -->
```toml
host = "10.0.0.1"
```

<!-- file: servers/b.toml -->
```toml
# the second server
host = "10.0.0.2"
port = 8080
```

<!-- file: eu.yaml -->
```yaml
zone: eu-west-1
```

```python
>>> cluster = Cluster.load("cluster.toml", section_files = {"servers": "servers/*.toml", "regions": ["eu.yaml", optional("us.yaml")]})
>>> cluster.servers
[Server(host='10.0.0.1', port=Port(80)), Server(host='10.0.0.2', port=Port(8080))]
>>> cluster.regions
{'eu': Region(zone='eu-west-1')}
```

- The key is the field's key path as a file has it (`"cluster.servers"` for a list inside a section). It
  must be a `list[X]`, `tuple[X, ...]` or `dict[str, X]` of sections; anything else is a `TypeError` naming it.
- The value is a glob, its files taken **in the order of their names**, or a list of files in its own order
  (`optional` allowed). A glob that matches nothing gives an empty list; a path without a wildcard is one
  file, which must be there.
- **Each file is one item, read whole**, in its own format (by its suffix): ini can hold an item, though
  not a list of them. `section` doesn't apply to these files. For a dictionary, a file's name without its
  suffix is the item's key (`eu.yaml` is `regions.eu`); two files with one name (`eu.yaml` and `eu.toml`)
  are a `ValueError`.
- **The items replace that key's value from the files**, and go under everything else: see
  [the order of the layers](#the-order-of-the-layers).
- A problem names the item's file and its line: `servers/b.toml:3: servers[1].port: ...`, a missing key
  too (`servers/b.toml: servers[1].host: missing key`), and `sources_of` says `"servers[1].port": "servers/b.toml:3"`.

### Overrides for one run

```python
from cfgcast import parse_overrides

app = App.load("app.toml", overrides = {"db": {"port": 9090}})                     # from code
app = App.load("app.toml", overrides = parse_overrides(["db.port=9090", "debug=true"], App))
```

In a program, the texts are its arguments: `parse_overrides(sys.argv[1:], App)` for
`python run.py db.port=9090 debug=true`.

- **Overrides go over everything**, the environment included.
- They are checked like every other value, and a problem in one names `overrides`
  (`overrides: db.port: ...`). An unknown key is refused as in a file, with the same guess
  (`overrides: debgu: key not in the schema (did you mean 'debug'?)`).
- `parse_overrides` turns `KEY=VALUE` texts into that dictionary. A dot separates levels, and the value is
  everything after the first `=`. Values stay text and are converted by the load. A list field takes
  `hosts=a,b` or a JSON array, a dictionary field a JSON object. A key is matched as written, and otherwise
  regardless of case and with `_` for `-`. An argument that isn't `KEY=VALUE` is a `ValueError` naming its
  position, never its value (`override 2 is not KEY=VALUE (db.port=9090)`).

```python
>>> parse_overrides(["db.port=9090", "debug=true", "hosts=a,b"], App)
{'db': {'port': '9090'}, 'debug': 'true', 'hosts': ['a', 'b']}
```

### Where each value came from

```python
>>> from cfgcast import sources_of
>>> app = App.load(["base.toml", "prod.yaml"], env_prefix = "APP_", env = {"APP_DB__PORT": "6543"}, overrides = {"debug": True})
>>> sources_of(app)
{'name': 'base.toml:1', 'db.host': 'prod.yaml:3', 'db.port': 'APP_DB__PORT', 'db.password': 'base.toml:5', 'debug': 'overrides', 'hosts': '(default)'}
>>> sources_of(app.db)
{'host': 'prod.yaml:3', 'port': 'APP_DB__PORT', 'password': 'base.toml:5'}
```

- Keyed by path, as messages write it (`servers[0].host`). Each value is `file:line`, the variable,
  `overrides`, or `(default)` where nothing set it (`<dict>` for a value given to `from_dict`). It holds
  names only, never values, so it is safe for a start-up log.
- `sources_of(app.db)` gives that section's own keys (`host`, not `db.host`).
- It describes the load: a value assigned later (with `frozen = False`) still shows where the loaded one
  came from. A configuration that wasn't loaded, such as `App(name = "x", ...)`, a copy
  (`dataclasses.replace`, `copy`), or one that was pickled and loaded back, is a `ValueError`.
- It is kept beside the configuration, not in it: `vars(app)`, `==` and pickle don't see it.

### The order of the layers

Every source of a load goes over the ones before it, from the lowest to the highest:

1. the files, in the order given (`section` applies to each);
2. `section_files`, whose items replace that key's value from the files;
3. the secrets directory (`secrets_dir`);
4. the `.env` files (`env_file`), in the order given;
5. the environment (`env_prefix`, with `env` in place of `os.environ` if given);
6. `overrides`.

Sections merge key by key at every step; any other value, a list included, is replaced whole. Unknown and
missing keys are checked once, on the result, and every problem names the source its value came from.
