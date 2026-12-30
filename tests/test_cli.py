import subprocess
import sys
import tomllib
from pathlib import Path


def test_installed_command_reports_the_project_version() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    command = Path(sys.executable).with_name("fox-dash")
    result = subprocess.run([command, "--version"], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == project["version"]
