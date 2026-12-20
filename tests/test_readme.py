"""
The examples of README.md and of the site's pages (the `nav` of mkdocs.yml) run, and print what they say.

Each page runs in a temporary folder of its own (the current directory, and first on `sys.path`), its blocks in order,
its Python in one namespace. The markers, an HTML comment on the line before a fenced block (GitHub, PyPI and the site
don't show them):

    <!-- file: PATH -->     the block after it (any language) is written to PATH in the page's folder (a relative path;
                            folders are made), and nothing else: a file the Python below loads, or a module it imports
    <!-- no-run -->         the ```python block after it is only compiled (a fragment, or code that needs what a page
                            can't give: /run/secrets, a real environment)
    <!-- output -->         the block after it is what the ```python block before it printed, compared whole (each line
                            without its trailing spaces): its stdout, then `Category: message` of each warning it
                            issued, then `ExceptionName: message` if it raised (raising is a failure without this)

Every other ```python block is run: one with `>>>` lines as a doctest (ELLIPSIS and NORMALIZE_WHITESPACE on, so a
long output may be wrapped and `...` stands for anything), any other as a script. Other blocks are only text. A page
with a YAML block or a YAML file is skipped where PyYAML isn't installed.
"""
from collections.abc import Iterator
from contextlib import redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
import doctest
import importlib.util
import io
import re
import sys
import textwrap
import traceback
import warnings

import pytest

ROOT = Path(__file__).resolve().parent.parent
MARKERS = ("file", "no-run", "output")


def _nav() -> list[Path]:
    """The pages of mkdocs.yml's nav, but its home page (the README) and the changelog: read without PyYAML."""
    nav = (ROOT / "mkdocs.yml").read_text(encoding = "utf-8").split("\nnav:\n", 1)[1]
    names = re.findall(r"^\s+-\s*[^:\n]+:\s*(\S+\.md)\s*$", nav.split("\n\n", 1)[0], re.MULTILINE)
    return [ROOT / "docs" / name for name in names if name not in ("index.md", "changelog.md")]


PAGES = [ROOT / "README.md", *_nav()]


@dataclass
class Block:
    kind: str                                       # the fence's language: python, toml, text ...
    source: str
    line: int                                       # where the code starts in the page
    marks: dict[str, str] = field(default_factory = dict)


def blocks(text: str) -> list[Block]:
    """Every fenced block, with the marker on the line before it (a block in a list item is dedented)."""
    found: list[Block] = []
    lines = text.splitlines()
    marks: dict[str, str] = {}
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if (marker := re.fullmatch(r"<!--\s*([\w-]+)\s*(?::\s*(\S+))?\s*-->", line)) is not None:
            marks[marker[1]] = marker[2] or ""
        elif line.startswith("```"):
            fence = line[:len(line) - len(line.lstrip("`"))]
            end = next(j for j in range(index + 1, len(lines)) if lines[j].strip() == fence)
            source = textwrap.dedent("\n".join(lines[index + 1:end]))
            found.append(Block(line[len(fence):].strip().lower(), source, index + 2, marks))
            marks = {}
            index = end
        elif line:
            marks = {}                              # a marker belongs to the block right after it
        index += 1
    return found


def _name(page: Path) -> str:
    return page.relative_to(ROOT).as_posix() if page.is_relative_to(ROOT) else page.name


def _same(said: str, printed: str) -> bool:
    def lines(text: str) -> list[str]:
        return [line.rstrip() for line in text.strip("\n").splitlines()]
    return lines(said) == lines(printed)


def _run_doctest(block: Block, namespace: dict, where: str) -> str:
    """A `>>>` block, in the page's namespace: what failed, or nothing."""
    test = doctest.DocTestParser().get_doctest(block.source, namespace, where, where, block.line - 1)
    runner = doctest.DocTestRunner(optionflags = doctest.ELLIPSIS | doctest.NORMALIZE_WHITESPACE)
    report = io.StringIO()
    runner.run(test, out = report.write, clear_globs = False)
    namespace.update(test.globs)                    # the names it made, for the blocks after it
    return report.getvalue() if runner.failures else ""


def _run_script(block: Block, namespace: dict, where: str) -> tuple[str, BaseException | None]:
    """A script block, in the page's namespace: what it printed (stdout, then its warnings), and what it raised."""
    printed = io.StringIO()
    raised: BaseException | None = None
    with warnings.catch_warnings(record = True) as issued, redirect_stdout(printed):
        warnings.simplefilter("always")
        try:
            exec(compile(block.source, where, "exec"), namespace)
        except Exception as error:
            raised = error
    said = printed.getvalue() + "".join(f"{one.category.__name__}: {one.message}\n" for one in issued)
    if raised is not None:
        said += f"{type(raised).__name__}: {raised}\n"
    return said, raised


def run_page(page: Path, folder: Path) -> list[str]:
    """Every block of the page, in order, in the folder (already the current directory): what failed."""
    failures: list[str] = []
    namespace: dict = {"__name__": "__readme__"}
    last: tuple[str, BaseException | None] | None = None
    page_blocks = blocks(page.read_text(encoding = "utf-8"))
    for number, block in enumerate(page_blocks):
        where = f"{_name(page)}:{block.line}"
        unknown = set(block.marks) - set(MARKERS)
        if unknown:
            failures.append(f"{where}: unknown marker {sorted(unknown)}: the markers are {MARKERS}")
            continue
        if "file" in block.marks:
            path = folder / block.marks["file"]
            if not path.resolve().is_relative_to(folder.resolve()):
                failures.append(f"{where}: <!-- file: {block.marks['file']} --> is not inside the page's folder")
                continue
            path.parent.mkdir(parents = True, exist_ok = True)
            path.write_text(block.source + "\n", encoding = "utf-8")
            continue
        if "output" in block.marks:
            if last is None:
                failures.append(f"{where}: <!-- output --> after no python block that ran")
            elif not _same(block.source, last[0]):
                failures.append(f"{where}: the page says:\n{block.source}\n--- it prints:\n{last[0]}")
            last = None
            continue
        if last is not None and last[1] is not None:
            failures.append(f"{where}: the block above raised, and no <!-- output --> says so:\n"
                            + "".join(traceback.format_exception(last[1])))
        last = None
        if block.kind not in ("python", "py", "pycon"):
            continue
        doctest_block = re.search(r"^>>> ", block.source, re.MULTILINE) is not None
        if not doctest_block:
            try:
                compile(block.source, where, "exec")
            except SyntaxError as error:
                failures.append(f"{where}: {error}")
                continue
        if "no-run" in block.marks:
            continue
        if doctest_block:
            failed = _run_doctest(block, namespace, where)
            if failed:
                failures.append(failed)
        else:
            last = _run_script(block, namespace, where)
    if last is not None and last[1] is not None:
        failures.append(f"{_name(page)}: its last block raised, and no <!-- output --> says so:\n"
                        + "".join(traceback.format_exception(last[1])))
    return failures


def _needs_yaml(page: Path) -> bool:
    return any(block.kind in ("yaml", "yml") or block.marks.get("file", "").endswith((".yaml", ".yml"))
               for block in blocks(page.read_text(encoding = "utf-8")))


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The page's folder: the current directory, first on sys.path, and the modules it held forgotten after."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    for variable in ("NO_COLOR", "CLITINT_COLOURS_OFF", "FORCE_COLOR"):
        monkeypatch.delenv(variable, raising = False)
    yield tmp_path
    for name, module in list(sys.modules.items()):
        if str(getattr(module, "__file__", None) or "").startswith(str(tmp_path)):
            del sys.modules[name]


def test_the_nav_has_the_pages() -> None:
    assert len(PAGES) >= 6
    missing = [_name(page) for page in PAGES if not page.is_file()]
    assert not missing, f"in mkdocs.yml's nav, not in docs/: {missing}"


@pytest.mark.parametrize("page", PAGES, ids = [_name(page) for page in PAGES])
def test_the_examples_run(page: Path, folder: Path) -> None:
    if not page.is_file():
        pytest.skip(f"{_name(page)} isn't written")
    if _needs_yaml(page) and importlib.util.find_spec("yaml") is None:
        pytest.skip("PyYAML isn't installed")
    found = blocks(page.read_text(encoding = "utf-8"))
    assert any(block.kind == "python" and "no-run" not in block.marks for block in found), "no example is run"
    failures = run_page(page, folder)
    assert not failures, "\n\n".join(failures)


def test_a_wrong_output_and_an_exception_are_caught(tmp_path: Path, folder: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "<!-- file: a.json -->\n```json\n{\"x\": 1}\n```\n\n"
        "```python\nimport json\nprint(json.load(open('a.json')))\n```\n\n<!-- output -->\n```text\n{'x': 2}\n```\n\n"
        "```python\n>>> 1 + 1\n3\n```\n\n"
        "```python\nraise ValueError('nope')\n```\n\n"
        "<!-- no-run -->\n```python\nraise ValueError('never run')\n```\n\n"
        "<!-- outptu -->\n```text\n```\n",
        encoding = "utf-8",
        )
    failures = run_page(page, folder)
    assert len(failures) == 4, failures
    assert "--- it prints:\n{'x': 1}" in failures[0]
    assert "Expected:\n    3\nGot:\n    2" in failures[1]
    assert "raised, and no <!-- output -->" in failures[2] and "ValueError: nope" in failures[2]
    assert "unknown marker ['outptu']" in failures[3]
