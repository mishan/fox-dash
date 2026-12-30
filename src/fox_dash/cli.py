import argparse
from importlib.metadata import version
from pathlib import Path

from fox_dash import demo
from fox_dash.render import render, scene


def main() -> None:
    parser = argparse.ArgumentParser(prog="fox-dash")
    parser.add_argument("--version", action="version", version=version("fox-dash"))
    commands = parser.add_subparsers(dest="command", required=True)
    draw = commands.add_parser("demo", help="draw the dashboard from made-up data")
    draw.add_argument("file", type=Path, help="the PNG to write")
    args = parser.parse_args()
    args.file.write_bytes(render(demo.SNAPSHOT, demo.UPDATED, scene("plain")))
