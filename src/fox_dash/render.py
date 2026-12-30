"""Draws a snapshot as the 1-bit PNG the panel shows."""

import io
import re
from datetime import time
from functools import cache
from importlib.resources import files

from jinja2 import Environment, PackageLoader, StrictUndefined
from PIL import Image, ImageFont
from resvg_py import svg_to_bytes

from fox_dash.snapshot import Snapshot

WIDTH, HEIGHT = 800, 480
MIN_FONT_SIZE = 14
BLACK_BELOW = 141  # of 255; keeps thin strokes as heavy as they were drawn

CHART_X = (26, 222)
CHART_Y = (292, 248)  # the lowest reading, the highest

# Characters XML 1.0 can't hold, escaped or not
NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


@cache
def _font_data() -> bytes:
    return (files("fox_dash") / "fonts" / "Fredoka.ttf").read_bytes()


@cache
def _font(size: int, weight: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(io.BytesIO(_font_data()), size)
    axes = {"Weight": weight}
    font.set_variation_by_axes(
        [axes.get(_axis_name(a["name"]), a["default"] or 0) for a in font.get_variation_axes()]
    )
    return font


def _axis_name(name: bytes | str | None) -> str:
    return name.decode() if isinstance(name, bytes) else name or ""


def fit(text: str, size: int, width: int, weight: int = 500) -> tuple[str, int]:
    """The text and font size that fit the width: smaller first, then cut short."""
    text = " ".join(NOT_XML.sub("", text).split())
    while size > MIN_FONT_SIZE and _font(size, weight).getlength(text) > width:
        size -= 1
    if _font(size, weight).getlength(text) <= width:
        return text, size
    while text and _font(size, weight).getlength(text + "...") > width:
        text = text[:-1].rstrip()
    return text + "...", size


def chart_points(history: tuple[float, ...]) -> list[tuple[float, float]]:
    if len(history) < 2:
        return []
    low, high = min(history), max(history)
    (left, right), (bottom, top) = CHART_X, CHART_Y
    return [
        (
            left + (right - left) * i / (len(history) - 1),
            bottom + (top - bottom) * ((v - low) / (high - low) if high > low else 0.5),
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


def render(snapshot: Snapshot, updated: time, scene_svg: str) -> bytes:
    svg = _templates.get_template("dashboard.svg.j2").render(
        s=snapshot,
        updated=updated,
        scene=scene_svg,
        fit=fit,
        points=chart_points(snapshot.history),
    )
    drawn = svg_to_bytes(svg_string=svg, skip_system_fonts=True, font_data=[_font_data()])
    gray = Image.open(io.BytesIO(drawn)).convert("L")
    out = io.BytesIO()
    gray.point(lambda v: 0 if v < BLACK_BELOW else 255).convert("1").save(out, "PNG")
    return out.getvalue()
