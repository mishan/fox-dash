import argparse
import asyncio
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import aiohttp

from fox_dash import demo
from fox_dash.config import ConfigError, load
from fox_dash.ha import HomeAssistant, HomeAssistantError
from fox_dash.render import render, scene
from fox_dash.source import Source


async def _draw(config_file: Path) -> bytes:
    config, token = load(config_file)
    async with aiohttp.ClientSession() as session:
        source = Source(config, HomeAssistant(session, str(config.home_assistant.url), token))
        snapshot = await source.read(datetime.now(UTC))
    return render(snapshot, datetime.now().time(), scene("plain"))


def main() -> None:
    parser = argparse.ArgumentParser(prog="fox-dash")
    parser.add_argument("--version", action="version", version=version("fox-dash"))
    commands = parser.add_subparsers(dest="command", required=True)
    made_up = commands.add_parser("demo", help="draw the dashboard from made-up data")
    draw = commands.add_parser("draw", help="read Home Assistant once and draw the dashboard")
    draw.add_argument("config", type=Path, help="see config.example.toml")
    for command in (made_up, draw):
        command.add_argument("file", type=Path, help="the PNG to write")
    args = parser.parse_args()
    if args.command == "demo":
        picture = render(demo.SNAPSHOT, demo.UPDATED, scene("plain"))
    else:
        try:
            picture = asyncio.run(_draw(args.config))
        except (ConfigError, HomeAssistantError) as e:
            parser.exit(1, f"fox-dash: {e}\n")
    args.file.write_bytes(picture)
