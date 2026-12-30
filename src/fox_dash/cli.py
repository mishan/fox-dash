import argparse
import asyncio
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import aiohttp

from fox_dash import demo
from fox_dash.config import ConfigError, load
from fox_dash.ha import HomeAssistant, HomeAssistantError, TokenRefusedError
from fox_dash.render import render, scene
from fox_dash.source import Source


async def _draw(config_file: Path) -> bytes:
    config, token = load(config_file)
    async with aiohttp.ClientSession() as session:
        source = Source(config, HomeAssistant(session, str(config.home_assistant.url), token))
        now = datetime.now(UTC)
        snapshot = await source.read(now)
    return render(snapshot, now.astimezone(source.zone).time(), scene("plain"))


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
        except (ConfigError, TokenRefusedError) as e:
            parser.exit(1, f"fox-dash: {e}\n")
        except HomeAssistantError as e:
            check = "http or https, the port, and no path after it"
            parser.exit(1, f"fox-dash: {e}\nCheck home_assistant.url in {args.config}: {check}.\n")
    try:
        args.file.write_bytes(picture)
    except OSError as e:
        parser.exit(1, f"fox-dash: can't write {args.file}: {e.strerror}\n")
