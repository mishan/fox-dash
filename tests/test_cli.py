import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from PIL import Image, ImageChops


def test_installed_command_reports_the_project_version() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    command = Path(sys.executable).with_name("fox-dash")
    result = subprocess.run([command, "--version"], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == project["version"]


@pytest.mark.parametrize(
    "options",
    [
        (["--date", "2026-07-10"], ["--date", "2026-10-31"]),
        (["--time", "12:00"], ["--time", "23:30"]),
        (["--weather", "cloud"], ["--weather", "storm"]),
    ],
)
def test_demo_can_be_drawn_as_at_another_moment(
    tmp_path: Path, options: tuple[list[str], list[str]]
) -> None:
    command = Path(sys.executable).with_name("fox-dash")
    pictures = []
    for i, chosen in enumerate(options):
        file = tmp_path / f"{i}.png"
        subprocess.run([command, "demo", "--weather", "cloud", *chosen, file], check=True)
        pictures.append(Image.open(file).convert("L").crop((230, 60, 554, 336)))
    assert ImageChops.difference(*pictures).getbbox() is not None
