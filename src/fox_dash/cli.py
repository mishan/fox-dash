import argparse
from importlib.metadata import version


def main() -> None:
    parser = argparse.ArgumentParser(prog="fox-dash")
    parser.add_argument("--version", action="version", version=version("fox-dash"))
    parser.parse_args()
    parser.error("there is nothing to run yet")
