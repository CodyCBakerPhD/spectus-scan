import pathlib
import re

import yaml

from spectus_scan.config import validate_config_text

WORKFLOWS = pathlib.Path(__file__).parent.parent / ".github" / "workflows"


def test_the_config_that_the_first_scan_starts_with_is_valid():
    steps = yaml.safe_load((WORKFLOWS / "scan.yml").read_text())["jobs"]["scan"]["steps"]
    (script,) = [step["run"] for step in steps if step.get("name") == "Start the config branch"]
    (config,) = re.findall(r"cat > config\.json <<JSON\n(.*?\n)JSON\n", script, flags=re.DOTALL)
    assert "${REPOSITORY%%/*}" in config
    assert validate_config_text(config.replace("${REPOSITORY%%/*}", "octocat"), check_format=True) == []
