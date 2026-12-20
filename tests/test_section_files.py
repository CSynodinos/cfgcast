"""`App.load(..., section_files = {...})`: a list, tuple or dictionary of sections read one file per item (`_load`)."""
from dataclasses import field
from pathlib import Path
import json
import os

import pytest

from enforced.data_types import Port, SecretStr
from cfgcast import Config, ConfigError, optional, sources_of


class Server(Config):
    host: str
    port: Port = 80
    tags: list[str] = field(default_factory = list)
    password: SecretStr | None = None


class Cluster(Config):
    servers: tuple[Server, ...] = ()


class Fleet(Config):
    name: str
    servers: list[Server] = field(default_factory = list)
    by_region: dict[str, Server] = field(default_factory = dict)
    cluster: Cluster = field(default_factory = Cluster)
    main: Server | None = None


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents = True, exist_ok = True)
    path.write_text(text, encoding = "utf-8")
    return path


@pytest.fixture
def fleet(tmp_path: Path) -> Path:
    _write(tmp_path / "servers" / "b.json", json.dumps({"host": "b", "port": 82}))
    _write(tmp_path / "servers" / "a.toml", 'host = "a"\nport = 81\n')
    _write(tmp_path / "servers" / "c.ini", "[DEFAULT]\nhost = c\ntags = x, y\n")
    return _write(tmp_path / "fleet.toml", 'name = "fleet"\n\n[[servers]]\nhost = "from the file"\n')


def test_each_file_of_a_glob_is_one_item_in_the_order_of_their_names(tmp_path, fleet):
    app = Fleet.load(fleet, section_files = {"servers": str(tmp_path / "servers" / "*")})
    assert [(s.host, s.port, s.tags) for s in app.servers] == [("a", 81, []), ("b", 82, []), ("c", 80, ["x", "y"])]
    found = sources_of(app)
    assert found["name"] == f"{fleet}:1"
    assert found["servers[0].port"] == f"{tmp_path / 'servers' / 'a.toml'}:2"
    assert found["servers[1].host"] == str(tmp_path / "servers" / "b.json") + ":1"
    assert found["servers[2].port"] == "(default)"


def test_a_list_of_files_in_its_order_optional_ones_too(tmp_path, fleet):
    files = [tmp_path / "servers" / "b.json", optional(tmp_path / "servers" / "absent.toml"), tmp_path / "servers" / "a.toml"]
    app = Fleet.load(fleet, section_files = {"servers": files})
    assert [s.host for s in app.servers] == ["b", "a"]
    with pytest.raises(FileNotFoundError):
        Fleet.load(fleet, section_files = {"servers": [tmp_path / "servers" / "absent.toml"]})


def test_a_dictionary_takes_each_files_name_as_its_key_and_a_tuple_and_a_key_path_work(tmp_path, fleet):
    app = Fleet.load(fleet, section_files = {"by_region": tmp_path / "servers" / "*.*", "cluster.servers": [tmp_path / "servers" / "a.toml"]})
    assert {key: server.host for key, server in app.by_region.items()} == {"a": "a", "b": "b", "c": "c"}
    assert app.cluster.servers == (Server(host = "a", port = 81),)
    assert sources_of(app)["by_region.b.port"] == str(tmp_path / "servers" / "b.json") + ":1"


def test_two_files_of_one_name_in_a_dictionary_are_refused(tmp_path, fleet):
    _write(tmp_path / "servers" / "a.json", '{"host": "x"}')
    with pytest.raises(ValueError, match = "are both the item 'a' of by_region"):
        Fleet.load(fleet, section_files = {"by_region": str(tmp_path / "servers" / "a.*")})


def test_a_problem_names_the_items_file_and_its_line(tmp_path, fleet):
    _write(tmp_path / "servers" / "b.json", '{\n  "host": "b",\n  "port": "nope",\n  "prot": 1\n}')
    _write(tmp_path / "servers" / "c.ini", "[DEFAULT]\ntags = x\n")
    with pytest.raises(ConfigError) as caught:
        Fleet.load(fleet, section_files = {"servers": str(tmp_path / "servers" / "*")})
    b, c = str(tmp_path / "servers" / "b.json"), str(tmp_path / "servers" / "c.ini")
    assert sorted(e["loc"] for e in caught.value.errors()) == sorted([
        [b, "servers", 1, "port"], [b, "servers", 1, "prot"], [c, "servers", 2, "host"]])
    text = str(caught.value)
    assert f"    {b}:3: servers[1].port: " in text and f"    {b}:4: servers[1].prot: " in text
    assert f"    {c}: servers[2].host: missing key" in text
    assert caught.value.files == (str(fleet), str(tmp_path / "servers" / "a.toml"), b, c)


def test_a_secret_of_an_item_is_never_shown(tmp_path, fleet):
    _write(tmp_path / "one" / "a.toml", 'host = "a"\npassword = 12345\nport = "x"\n')
    with pytest.raises(ConfigError) as caught:
        Fleet.load(fleet, section_files = {"servers": str(tmp_path / "one" / "*.toml")})
    assert "12345" not in str(caught.value) and "12345" not in caught.value.json()


def test_the_items_replace_the_files_value_and_what_is_over_them_wins(tmp_path, fleet):
    glob = str(tmp_path / "servers" / "*")
    app = Fleet.load(fleet, section_files = {"servers": glob}, overrides = {"servers": [{"host": "o"}]})
    assert [s.host for s in app.servers] == ["o"] and sources_of(app)["servers[0].host"] == "overrides"
    env = {"APP_SERVERS": '[{"host": "e"}]'}
    assert [s.host for s in Fleet.load(fleet, section_files = {"servers": glob}, env_prefix = "APP_", env = env).servers] == ["e"]


def test_a_glob_that_matches_nothing_is_an_empty_list_and_a_path_without_one_must_be_there(tmp_path, fleet):
    nothing = str(tmp_path / "none" / "*.toml")
    app = Fleet.load(fleet, section_files = {"servers": nothing, "by_region": nothing})
    assert app.servers == [] and app.by_region == {} and sources_of(app)["servers"] == nothing
    with pytest.raises(FileNotFoundError):
        Fleet.load(fleet, section_files = {"servers": tmp_path / "none" / "a.toml"})


def test_section_files_alone_and_the_section_of_the_files_doesnt_apply_to_them(tmp_path, fleet):
    app = Fleet.load([], section_files = {"servers": [tmp_path / "servers" / "a.toml"]}, overrides = {"name": "n"})
    assert app.servers == [Server(host = "a", port = 81)]
    tool = _write(tmp_path / "pyproject.toml", '[tool.fleet]\nname = "t"\n')
    app = Fleet.load(tool, section = "tool.fleet", section_files = {"servers": [tmp_path / "servers" / "a.toml"]})
    assert app.servers == [Server(host = "a", port = 81)]


@pytest.mark.parametrize("key", ["name", "main", "nope", "servers.host", "cluster", "cluster.nope", 5])
def test_a_key_path_that_is_no_list_or_dictionary_of_sections_is_a_type_error(fleet, key):
    with pytest.raises(TypeError, match = f"section_files: {key!r} is no list, tuple or dictionary of sections of Fleet"):
        Fleet.load(fleet, section_files = {key: "x/*.toml"})        # type: ignore[dict-item]


def test_what_is_no_glob_or_list_of_files_is_a_type_error(tmp_path, fleet):
    with pytest.raises(TypeError, match = "section_files must be a dictionary"):
        Fleet.load(fleet, section_files = ["servers"])              # type: ignore[arg-type]
    with pytest.raises(TypeError, match = r"section_files\['servers'\] must be a path or a list of paths, got 5"):
        Fleet.load(fleet, section_files = {"servers": 5})           # type: ignore[dict-item]
    with pytest.raises(TypeError, match = r"section_files\['servers'\]: a glob or a list of files"):
        Fleet.load(fleet, section_files = {"servers": optional("x/*.toml")})    # type: ignore[dict-item]


def test_every_format_is_known_before_any_file_is_read(tmp_path, fleet):
    _write(tmp_path / "servers" / "notes.txt", "")
    with pytest.raises(ValueError, match = "notes.txt"):
        Fleet.load(tmp_path / "absent.toml", section_files = {"servers": str(tmp_path / "servers" / "*")})
    assert os.path.exists(tmp_path / "servers" / "notes.txt")


# ── after the review of 2026-12-20 ──────────────────────────────────────────

def test_a_dictionary_of_items_replaces_the_files_dictionary_and_is_not_merged_with_it(tmp_path):
    main = _write(tmp_path / "main.toml", 'name = "m"\n\n[by_region.us]\nhost = "u"\nport = 1\n\n'
                                          '[by_region.eu]\nhost = "x"\ntags = ["from", "main"]\n')
    _write(tmp_path / "regions" / "eu.toml", 'host = "e"\nport = 2\n')
    app = Fleet.load(main, section_files = {"by_region": str(tmp_path / "regions" / "*.toml")})
    assert list(app.by_region) == ["eu"]                            # us is gone: the items replace the file's dictionary
    assert app.by_region["eu"] == Server(host = "e", port = 2)      # eu is its file's alone: no tags from main.toml
    assert sources_of(app)["by_region.eu.port"] == f"{tmp_path / 'regions' / 'eu.toml'}:2"


def test_a_glob_that_matches_nothing_empties_the_files_dictionary_and_list(tmp_path):
    main = _write(tmp_path / "main.toml", 'name = "m"\n\n[[servers]]\nhost = "s"\n\n[by_region.us]\nhost = "u"\n')
    nothing = str(tmp_path / "none" / "*.toml")
    app = Fleet.load(main, section_files = {"servers": nothing, "by_region": nothing})
    assert app.servers == [] and app.by_region == {}


def test_a_list_of_items_replaces_the_files_list_whatever_its_length(tmp_path):
    main = _write(tmp_path / "main.toml", 'name = "m"\n\n[[servers]]\nhost = "s0"\ntags = ["t"]\n\n'
                                          '[[servers]]\nhost = "s1"\n\n[[servers]]\nhost = "s2"\n')
    _write(tmp_path / "servers" / "a.toml", 'host = "a"\n')
    app = Fleet.load(main, section_files = {"servers": str(tmp_path / "servers" / "*.toml")})
    assert app.servers == [Server(host = "a")]                      # not s0's tags under a, not s1 and s2 after it


def test_the_cfg_type_of_the_main_files_doesnt_apply_to_the_items(tmp_path):
    main = _write(tmp_path / "main.toml", 'name = "m"\n')
    _write(tmp_path / "servers" / "a.json", json.dumps({"host": "a", "port": 81}))
    app = Fleet.load(main, "toml", section_files = {"servers": str(tmp_path / "servers" / "*")})
    assert app.servers == [Server(host = "a", port = 81)]
    app = Fleet.load(_write(tmp_path / "main.cfg", '{"name": "m"}'), "json",
                     section_files = {"servers": str(tmp_path / "servers" / "*")})
    assert app.name == "m" and app.servers == [Server(host = "a", port = 81)]


def test_the_cfg_type_of_the_main_files_doesnt_apply_to_yaml_items(tmp_path):
    pytest.importorskip("yaml")
    main = _write(tmp_path / "main.toml", 'name = "m"\n')
    _write(tmp_path / "servers" / "a.json", json.dumps({"host": "a"}))
    _write(tmp_path / "servers" / "b.yaml", "host: b\nport: 82\n")
    app = Fleet.load(main, "toml", section_files = {"servers": str(tmp_path / "servers" / "*")})
    assert app.servers == [Server(host = "a"), Server(host = "b", port = 82)]


def _loc_of(error: ConfigError, *path: object) -> list[object]:
    (found,) = [e["loc"] for e in error.errors() if e["loc"][1:] == list(path)]
    return found


def test_a_missing_key_with_no_main_file_names_no_item_file_nor_the_glob(tmp_path):
    glob = str(tmp_path / "srv" / "*.toml")
    _write(tmp_path / "srv" / "a.toml", 'host = "a"\n')
    _write(tmp_path / "srv" / "b.toml", "port = 1\n")              # its own missing host
    with pytest.raises(ConfigError) as caught:
        Fleet.load([], section_files = {"servers": glob})
    source = _loc_of(caught.value, "name")[0]
    assert source not in (str(tmp_path / "srv" / "a.toml"), str(tmp_path / "srv" / "b.toml"), glob)
    assert "a.toml" not in str(source) and "b.toml" not in str(source) and "*" not in str(source)
    assert _loc_of(caught.value, "servers", 1, "host")[0] == str(tmp_path / "srv" / "b.toml")
    assert not any(line.lstrip().startswith((str(tmp_path / "srv" / "a.toml"), glob)) and "name" in line
                   for line in str(caught.value).splitlines())


def test_a_missing_key_with_a_main_file_names_the_main_file(tmp_path):
    main = _write(tmp_path / "main.toml", "[cluster]\n")
    _write(tmp_path / "srv" / "a.toml", "port = 1\n")
    with pytest.raises(ConfigError) as caught:
        Fleet.load(main, section_files = {"servers": str(tmp_path / "srv" / "*.toml")})
    assert _loc_of(caught.value, "name")[0] == str(main)
    assert _loc_of(caught.value, "servers", 0, "host")[0] == str(tmp_path / "srv" / "a.toml")
