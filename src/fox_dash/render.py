"""Draws a snapshot as the 1-bit PNG the panel shows."""

import base64
import io
import unicodedata
from datetime import time
from functools import cache
from importlib.resources import files

from fontTools.ttLib import TTFont
from jinja2 import Environment, PackageLoader, StrictUndefined
from PIL import Image, ImageFont
from resvg_py import svg_to_bytes

from fox_dash.snapshot import Snapshot

WIDTH, HEIGHT = 800, 480
BLACK_BELOW = 141  # of 255; keeps thin strokes as heavy as they were drawn

CHART_X = (26, 222)
CHART_Y = (292, 248)  # bottom, top
CHART_MIN_SPAN = 4  # degrees; keeps a steady room from looking like a swing


@cache
def _font_data() -> bytes:
    return (files("fox_dash") / "fonts" / "Fredoka.ttf").read_bytes()


@cache
def _font(size: int, weight: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(io.BytesIO(_font_data()), size)
    font.set_variation_by_axes([weight, 100])  # weight, width
    return font


def text_width(text: str, size: int, weight: int = 500) -> float:
    return _font(size, weight).getlength(text)


@cache
def _characters() -> frozenset[int]:
    return frozenset(TTFont(io.BytesIO(_font_data())).getBestCmap())


def fit(text: str, size: int, width: float, weight: int, smallest: int) -> tuple[str, int]:
    """The text and font size that fit the width: smaller first, then cut short.

    Characters the font lacks are left out, as they would draw as boxes.
    """
    words = unicodedata.normalize("NFC", text).split()
    kept = ("".join(c for c in word if ord(c) in _characters()) for word in words)
    text = " ".join(word for word in kept if word)
    while size > smallest and text_width(text, size, weight) > width:
        size -= 1
    if text_width(text, size, weight) <= width:
        return text, size
    while text and text_width(text + "...", size, weight) > width:
        text = text[:-1].rstrip()
    return text + "...", size


def chart_points(history: tuple[float, ...]) -> list[tuple[float, float]]:
    if len(history) < 2:
        return []
    middle = (min(history) + max(history)) / 2
    span = max(max(history) - min(history), CHART_MIN_SPAN)
    (left, right), (bottom, top) = CHART_X, CHART_Y
    return [
        (
            left + (right - left) * i / (len(history) - 1),
            bottom + (top - bottom) * ((v - middle) / span + 0.5),
        )
        for i, v in enumerate(history)
    ]


_templates = Environment(
    loader=PackageLoader("fox_dash"),
    autoescape=True,
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def scene(name: str) -> str:
    return (files("fox_dash") / "art" / "fox" / f"{name}.svg").read_text()


def render(
    snapshot: Snapshot,
    updated: time,
    scene_svg: str,
    *,
    stale: bool = False,
    notice: str | None = None,
) -> bytes:
    """`stale` marks a picture too old to trust, still showing when it was last updated.
    A notice says why there is nothing to show yet, in place of the date and the tiles."""
    svg = _templates.get_template("dashboard.svg.j2").render(
        s=snapshot,
        updated=updated,
        stale=stale,
        notice=notice,
        text_width=text_width,
        scene=base64.b64encode(scene_svg.encode()).decode(),
        fit=fit,
        points=chart_points(snapshot.history),
    )
    drawn = svg_to_bytes(svg_string=svg, skip_system_fonts=True, font_data=[_font_data()])
    gray = Image.open(io.BytesIO(drawn)).convert("L")
    out = io.BytesIO()
    gray.point(lambda v: 0 if v < BLACK_BELOW else 255).convert("1").save(out, "PNG")
    return out.getvalue()
