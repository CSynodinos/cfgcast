# Example configurations

Two per format: `simple.*` (8 fields) and `complex.*` (nested, three levels). Every `simple.*` holds the
same data, and so does every `complex.*`, so loading any of them gives an equal object.

| format | files |
|---|---|
| JSON | `simple.json`, `complex.json` |
| TOML | `simple.toml`, `complex.toml` |
| YAML | `simple.yaml`, `complex.yaml` |
| ini | `simple.ini`, `complex.ini` |
| cfg | `simple.cfg`, `complex.cfg` (the ini format; `:` delimiters and `#` comments) |

Since 2026-11-15, one file per rule built then (the same data in every format of a set):

| files | what they hold |
|---|---|
| `fleet.json` / `.toml` / `.yaml` | a list of sections, each with a section of its own (`servers: list[Server]`, `[[servers]]` and `[servers.tls]` in TOML). No ini: it can't hold one |
| `schedule.*` (all five) | a `date`, a `time` and a `datetime` (TOML's own literals, YAML's bare date, text elsewhere), durations as text in every form enforced reads (`1h30m`, `PT1H30M`, `1:30:00`, `1h 30m`; a `list[timedelta]`), and a dictionary of sections (`[regions.eu]`) |
| `layers/base.toml`, `prod.yaml`, `local.ini` | three layers of one configuration, loaded in that order: a section merged, a value and a list replaced |
| `layers/secrets/` (since 2026-12-20) | a secrets directory: `db__user` and `DB__POOL__MAX_SIZE` (one file per key, named as a variable without its prefix, case ignored), and a `README` that names no field and is ignored. `secrets_dir = "cfgs/layers/secrets"` over the three layers |
| `fleet_parts/` (since 2026-12-20) | `fleet.*` again, its servers one file each: `fleet.toml` holds the name, `servers/01-web-1.toml`, `02-web-2.ini`, `03-db-1.json` one server each (`section_files = {"servers": "cfgs/fleet_parts/servers/*"}`, taken in the order of their names). ini holds an item, though not a list of them |
| `keys.*` (all five, since 2026-11-16) | keys that are no Python names: a reserved word (`class`), capitals and dashes (`X-Request-Id`), a kebab-case section (`[rate-limit]`, `max-size`). `tests/simulation.py` also asks them for the line of a key (`sources_of`) and makes a template of their schema |

## Format traps in these files

- **YAML**
  - `fallback_locale: no` is `False` in YAML 1.1 (PyYAML's default). The reader must use YAML 1.2 booleans
    (only `true` / `false`) so it stays the string `"no"`.
  - `version: "1.0"` is quoted: bare, it is the float `1.0`.
  - `support_phone: "+4915112345678"` is quoted: bare, it is read as a number.
  - `format: "{asctime} ..."` is quoted: a bare `{` starts a mapping.
- **TOML**: top-level keys must come before the first `[table]`; strings are always quoted
  (`fallback_locale = "no"`).
- **ini / cfg**
  - Top-level keys live in `[DEFAULT]` (ini has no key outside a section), and are not copied into the
    other sections.
  - A dotted section is nesting: `[db.pool]` is `pool` inside `db`.
  - A list is `a, b, c`, split on commas only where the schema field is a `list[...]`.
  - Every value is text: `true`, `5432` and `2.5` are converted by coercion.
  - `format = {asctime} {levelname} {message}` has no `%`: `configparser` would read it as interpolation
    (the reader must switch interpolation off).
- **JSON**: no comments, no trailing commas, and no `NaN` / `Infinity`.

## Left out of these examples, for later

Left out so that all formats can hold the same data. Each needs its own example when its rule is built:

- **`null` / `None`**: JSON and YAML have it, TOML and ini don't (the writer leaves the key out; loading gives
  the field its code default).
- **A `%` in a value**: `configparser` interpolation.
- **Multi-line strings, anchors and aliases (`&` / `*`) in YAML**, `[DEFAULT]` keys that clash with a section key.
- **A key the schema doesn't name** (`strict` on and off), a **missing key**, a **wrong type**: the invalid
  files are made on the fly by `tests/simulation.py`, not kept here.
