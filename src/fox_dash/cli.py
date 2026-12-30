import argparse
import asyncio
import logging
from dataclasses import replace
from datetime import UTC, date, datetime, time
from importlib.metadata import version
from pathlib import Path
from typing import get_args

import aiohttp
from aiohttp import web

from fox_dash import demo
from fox_dash.art import Art
from fox_dash.config import ArtConfig, ConfigError, kit_key, load
from fox_dash.ha import HomeAssistant, HomeAssistantError, TokenRefusedError
from fox_dash.panel import Panel
from fox_dash.render import render
from fox_dash.server import Server
from fox_dash.snapshot import Snapshot, Weather
from fox_dash.source import Source

log = logging.getLogger(__name__)


def _pretend(snapshot: Snapshot, at: time, art: Art, args: argparse.Namespace) -> bytes:
    snapshot = replace(
        snapshot, today=args.date or snapshot.today, weather=args.weather or snapshot.weather
    )
    at = args.time or at
    return render(snapshot, at, art.scene(snapshot, at))


async def _draw(args: argparse.Namespace) -> bytes:
    config, token = load(args.config)
    art = Art(args.config.parent, config.art)
    async with aiohttp.ClientSession() as session:
        source = Source(config, HomeAssistant(session, str(config.home_assistant.url), token))
        now = datetime.now(UTC)
        snapshot = await source.read(now)
    return _pretend(snapshot, now.astimezone(source.zone).time(), art, args)


async def _serve(config_file: Path) -> None:
    config, token = load(config_file)
    art = Art(config_file.parent, config.art)
    key = kit_key(config_file.parent / "secrets" / "kit-key")
    async with aiohttp.ClientSession() as session:
        source = Source(config, HomeAssistant(session, str(config.home_assistant.url), token))
        server = Server(config, key, source, Panel(config.title, art.scene))
        runner = web.AppRunner(server.app(), access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, port=config.server.port).start()
            log.info("ready for the kit on port %d", config.server.port)
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(prog="fox-dash")
    parser.add_argument("--version", action="version", version=version("fox-dash"))
    commands = parser.add_subparsers(dest="command", required=True)
    made_up = commands.add_parser("demo", help="draw the dashboard from made-up data")
    draw = commands.add_parser("draw", help="read Home Assistant once and draw the dashboard")
    draw.add_argument("config", type=Path, help="see config.example.toml")
    serve = commands.add_parser("serve", help="keep the picture up to date, and give it to the kit")
    serve.add_argument("config", type=Path, help="see config.example.toml")
    for command in (made_up, draw):
        command.add_argument("file", type=Path, help="the PNG to write")
        command.add_argument(
            "--date", type=date.fromisoformat, help="draw it as on this day, such as 2026-10-31"
        )
        command.add_argument("--time", type=time.fromisoformat, help="and at this hour, as 23:30")
        command.add_argument("--weather", choices=get_args(Weather.__value__))
    args = parser.parse_args()
    if args.command == "serve":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        try:
            asyncio.run(_serve(args.config))
        except ConfigError as e:
            parser.exit(1, f"fox-dash: {e}\n")
        except OSError as e:
            parser.exit(1, f"fox-dash: can't start: {e.strerror}\n")
        except KeyboardInterrupt:
            return
    if args.command == "demo":
        picture = _pretend(demo.SNAPSHOT, demo.UPDATED, Art(Path(), ArtConfig()), args)
    else:
        try:
            picture = asyncio.run(_draw(args))
        except (ConfigError, TokenRefusedError) as e:
            parser.exit(1, f"fox-dash: {e}\n")
        except HomeAssistantError as e:
            check = "http or https, the port, and no path after it"
            parser.exit(1, f"fox-dash: {e}\nCheck home_assistant.url in {args.config}: {check}.\n")
    try:
        args.file.write_bytes(picture)
    except OSError as e:
        parser.exit(1, f"fox-dash: can't write {args.file}: {e.strerror}\n")
