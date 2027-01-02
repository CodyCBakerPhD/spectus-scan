import pathlib
import tomllib

REPOSITORY = pathlib.Path(__file__).parent.parent


def test_the_changelog_starts_with_the_version():
    version = tomllib.loads((REPOSITORY / "pyproject.toml").read_text())["project"]["version"]
    headings = [line for line in (REPOSITORY / "CHANGELOG.md").read_text().splitlines() if line.startswith("## ")]
    assert headings[0] == f"## v{version}"
