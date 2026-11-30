"""
Redraw box and block characters in a Rich or Textual SVG screenshot as vector shapes.

Usage: uv run scripts/fix_svg_lines.py SOURCE.svg TARGET.svg
"""

import re
import sys
from html import unescape
from pathlib import Path
from typing import NamedTuple
from xml.sax.saxutils import escape

STROKE = 1.6  # Line thickness, in SVG pixels.
OVERLAP = 0.25  # Extra length at the cell edges, so neighbours leave no seam.

# Light box characters, as the sides they touch: u = up, d = down, l = left, r = right.
LINES = {
    "─": "lr",
    "│": "ud",
    "┌": "dr",
    "┐": "dl",
    "└": "ur",
    "┘": "ul",
    "├": "udr",
    "┤": "udl",
    "╴": "l",
    "╵": "u",
    "╶": "r",
    "╷": "d",
}
# Rounded corners, as the two sides they connect.
ARCS = {"╭": "dr", "╮": "dl", "╰": "ur", "╯": "ul"}
# Block characters, as (x, y, width, height) fractions of the cell.
BLOCKS = {
    "▔": (0, 0, 1, 1 / 8),
    "▁": (0, 7 / 8, 1, 1 / 8),
    "▊": (0, 0, 3 / 4, 1),
    "▎": (0, 0, 1 / 4, 1),
}

TEXT_RE = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.DOTALL)
ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
CLIP_RE = re.compile(r'<clipPath id="([^"]+)">\s*<rect x="[^"]*" y="([\d.]+)" width="[^"]*" height="([\d.]+)"')
CLASS_RE = re.compile(r"\.([\w-]+)\s*\{([^}]*)\}")
FILL_RE = re.compile(r"fill:\s*(#[0-9a-fA-F]+)")
PITCH_RE = re.compile(r"line-height:\s*([\d.]+)px")


class Cell(NamedTuple):
    """The box of one terminal cell, in SVG pixels."""

    x: float
    top: float
    width: float
    pitch: float  # Distance between two rows.
    height: float  # Row height, a little more than the pitch so rows overlap.

    @property
    def center_x(self) -> float:
        """Return the x of the cell middle."""
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        """Return the y of the cell middle."""
        return self.top + self.pitch / 2


def num(value: float) -> str:
    """Format a number with at most two decimals."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def line_path(sides: str, cell: Cell) -> str:
    """Build the path of a light line character."""
    half = STROKE / 2
    left, right = cell.x - OVERLAP, cell.x + cell.width + OVERLAP
    up, down = cell.top - OVERLAP, cell.top + cell.height + OVERLAP
    cx, cy = cell.center_x, cell.center_y
    parts: list[str] = []

    if "u" in sides and "d" in sides:
        parts.append(f"M{num(cx)} {num(up)}V{num(down)}")
    elif "u" in sides:
        # A half line stops at the middle, past the stroke width, so it joins cleanly.
        parts.append(f"M{num(cx)} {num(up)}V{num(cy + half)}")
    elif "d" in sides:
        parts.append(f"M{num(cx)} {num(cy - half)}V{num(down)}")

    if "l" in sides and "r" in sides:
        parts.append(f"M{num(left)} {num(cy)}H{num(right)}")
    elif "l" in sides:
        parts.append(f"M{num(left)} {num(cy)}H{num(cx + half)}")
    elif "r" in sides:
        parts.append(f"M{num(cx - half)} {num(cy)}H{num(right)}")
    return "".join(parts)


def arc_path(sides: str, cell: Cell) -> str:
    """Build the path of a rounded corner."""
    cx, cy = cell.center_x, cell.center_y
    radius = cell.width / 2
    down = "d" in sides
    right = "r" in sides
    vertical_dir = 1 if down else -1
    horizontal_dir = 1 if right else -1
    vertical_end = cell.top + cell.height + OVERLAP if down else cell.top - OVERLAP
    horizontal_end = cell.x + cell.width + OVERLAP if right else cell.x - OVERLAP
    # Down-right and up-left corners turn clockwise on screen.
    sweep = 1 if vertical_dir == horizontal_dir else 0
    return (
        f"M{num(cx)} {num(vertical_end)}"
        f"V{num(cy + vertical_dir * radius)}"
        f"A{num(radius)} {num(radius)} 0 0 {sweep} {num(cx + horizontal_dir * radius)} {num(cy)}"
        f"H{num(horizontal_end)}"
    )


def block_rect(char: str, cell: Cell, color: str) -> str:
    """Build the rect of a block character."""
    fx, fy, fw, fh = BLOCKS[char]
    # A full-width block overlaps its right neighbour to hide seams.
    width = fw * cell.width + (OVERLAP if fw == 1 else 0)
    # Same snapping as the background rects, so the edges line up with them.
    return (
        f'<rect fill="{color}" x="{num(cell.x + fx * cell.width)}" y="{num(cell.top + fy * cell.height)}" '
        f'width="{num(width)}" height="{num(fh * cell.height)}" shape-rendering="crispEdges" />'
    )


def shape(char: str, cell: Cell, color: str) -> str | None:
    """Return the SVG shape for a character, or None when it is normal text."""
    if char in LINES:
        path = line_path(LINES[char], cell)
    elif char in ARCS:
        path = arc_path(ARCS[char], cell)
    elif char in BLOCKS:
        return block_rect(char, cell, color)
    else:
        return None
    return f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{STROKE}" stroke-linejoin="miter" />'


def convert(svg: str) -> tuple[str, int]:
    """Return the new SVG text and the number of characters replaced."""
    clips = {m[1]: (float(m[2]), float(m[3])) for m in CLIP_RE.finditer(svg)}
    colors = {name: fill[1] for name, body in CLASS_RE.findall(svg) if (fill := FILL_RE.search(body))}
    pitch_match = PITCH_RE.search(svg)
    if pitch_match is None:
        raise SystemExit("No line-height found in the SVG.")
    pitch = float(pitch_match[1])
    replaced = 0

    def rewrite(match: re.Match[str]) -> str:
        nonlocal replaced
        attrs = dict(ATTR_RE.findall(match[1]))
        text = unescape(match[2])
        if not any(c in LINES or c in ARCS or c in BLOCKS for c in text):
            return match[0]
        clip_id = attrs["clip-path"].removeprefix("url(#").removesuffix(")")
        top, height = clips[clip_id]
        x0 = float(attrs["x"])
        width = float(attrs["textLength"]) / len(text)
        color = colors[attrs["class"]]
        text_attrs = " ".join(f'{k}="{v}"' for k, v in attrs.items() if k not in {"x", "textLength"})
        out: list[str] = []
        run_start = 0

        def flush(end: int) -> None:
            # Keep the text before a shape as its own text element.
            run = text[run_start:end]
            if run.strip(" \u00a0"):
                out.append(
                    f'<text {text_attrs} x="{num(x0 + run_start * width)}" textLength="{num(len(run) * width)}">'
                    f"{escape(run).replace('\u00a0', '&#160;')}</text>"
                )

        for i, char in enumerate(text):
            cell = Cell(x0 + i * width, top, width, pitch, height)
            if (drawn := shape(char, cell, color)) is not None:
                flush(i)
                run_start = i + 1
                out.append(drawn)
                replaced += 1
        flush(len(text))
        return "".join(out)

    return TEXT_RE.sub(rewrite, svg), replaced


def main() -> None:
    """Convert the SVG given as the first argument into the file given as the second."""
    if len(sys.argv) != 3:
        raise SystemExit("Usage: uv run scripts/fix_svg_lines.py SOURCE.svg TARGET.svg")
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    result, count = convert(source.read_text(encoding="utf-8"))
    target.write_text(result, encoding="utf-8")
    print(f"Replaced {count} characters. Wrote {target}.")


if __name__ == "__main__":
    main()
