import subprocess
import sys
import tomllib
from pathlib import Path

from PIL import Image, ImageChops


def test_installed_command_reports_the_project_version() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    command = Path(sys.executable).with_name("fox-dash")
    result = subprocess.run([command, "--version"], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == project["version"]


def test_demo_can_be_drawn_as_on_another_day(tmp_path: Path) -> None:
    command = Path(sys.executable).with_name("fox-dash")
    pictures = []
    for day in ("2026-07-10", "2026-10-31"):
        file = tmp_path / f"{day}.png"
        subprocess.run([command, "demo", "--date", day, file], check=True)
        pictures.append(Image.open(file).convert("L").crop((230, 60, 554, 336)))
    assert ImageChops.difference(*pictures).getbbox() is not None
