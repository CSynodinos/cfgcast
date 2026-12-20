"""
The budgets of the fuzz and soak tests (as kremy's). `pytest` runs both small (Hypothesis's `ci` profile, a few hundred
soak rounds); `pytest -m "fuzz or soak" --fuzz deep --soak 5000` goes hard, `--fuzz night` harder. `-m "not fuzz and
not soak"` leaves them out. The fuzz tests need Hypothesis (the `dev` extra); without it they are skipped, and the rest
runs.
"""
import pytest

try:
    from hypothesis import HealthCheck, settings
except ImportError:                                     # the fuzz tests skip themselves (pytest.importorskip)
    settings = None
else:
    #* ci: the same examples every run, so a pull request never goes red on an old bug by chance.
    settings.register_profile(
        "ci",
        max_examples = 150,
        deadline = None,
        derandomize = True,
        suppress_health_check = [HealthCheck.too_slow],
        )
    #* deep and night: new examples every run, and the blob that replays a failure printed with it.
    settings.register_profile(
        "deep",
        max_examples = 5_000,
        deadline = None,
        print_blob = True,
        suppress_health_check = [HealthCheck.too_slow],
        )
    settings.register_profile(
        "night",
        max_examples = 100_000,
        deadline = None,
        print_blob = True,
        suppress_health_check = list(HealthCheck),
        )


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--fuzz", default = "ci", choices = ["ci", "deep", "night"], help = "how hard the fuzz tests try")
    parser.addoption("--soak", default = 300, type = int, help = "how many rounds each soak test runs")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "fuzz: a fuzz test (its budget set by --fuzz)")
    config.addinivalue_line("markers", "soak: a soak test (its rounds set by --soak)")
    if settings is not None:
        settings.load_profile(str(config.getoption("--fuzz")))


@pytest.fixture
def soak_rounds(request: pytest.FixtureRequest) -> int:
    """How many rounds a soak test runs (`--soak`)."""
    return int(str(request.config.getoption("--soak")))
