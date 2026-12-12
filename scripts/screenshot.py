import argparse
import asyncio
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

from fix_svg_lines import convert

from kazesynth.adapters import ADAPTERS
from kazesynth.config.settings import Settings
from kazesynth.core.paths import Paths
from kazesynth.store import Store
from kazesynth.ui.app import KazeApp
from kazesynth.ui.screens.menu import MainMenu

CELL_WIDTH = 12.2  # Width of one terminal cell in a Textual SVG, in SVG pixels.
CELL_HEIGHT = 24.4  # Height of one terminal row.
FRAME_EXTRA = (18.0, 50.0)  # Width and height the window frame adds around the terminal.
CHROME_NAMES = ("chrome", "google-chrome", "chromium", "chromium-browser", "msedge", "microsoft-edge")
DEFAULT_OUTPUT = Path(__file__).parent.parent / "assets" / "social-preview.png"

TERMINAL_RE = re.compile(r'<g transform="translate\(([\d.]+), ([\d.]+)\)" clip-path')
FILL_RE = re.compile(r'<rect fill="(#[0-9a-fA-F]{6})"')
FRAME_FILL_RE = re.compile(r'<rect fill="(#[0-9a-fA-F]{6})" stroke=')
VIEW_BOX_RE = re.compile(r'viewBox="[^"]*"')


class Size(NamedTuple):
    width: int
    height: int


class _Idle:
    """A background process that never exits, so the app does not start a real one."""

    def poll(self) -> int | None:
        return None


def parse_size(text: str) -> Size:
    """Read a size like `1280x640`."""
    match = re.fullmatch(r"(\d+)x(\d+)", text)
    if match is None:
        raise argparse.ArgumentTypeError(f"{text!r} is not a size like 1280x640")
    return Size(int(match[1]), int(match[2]))


def find_chrome() -> Path:
    """Find a Chromium based browser that can render a page headless."""
    for name in CHROME_NAMES:
        if (found := shutil.which(name)) is not None:
            return Path(found)
    roots = [os.environ.get(name) for name in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
    candidates = [
        Path(root) / vendor
        for root in roots
        if root
        for vendor in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")
    ]
    candidates.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SystemExit("No Chrome, Chromium or Edge found. Use --chrome PATH.")


def columns(size: Size, rows: int, *, frame: bool) -> int:
    """The number of terminal columns that give the shape of the image with this many rows."""
    extra_width, extra_height = FRAME_EXTRA if frame else (0.0, 0.0)
    return round((size.width / size.height * (rows * CELL_HEIGHT + extra_height) - extra_width) / CELL_WIDTH)


async def capture(cols: int, rows: int) -> str:
    """Run the app headless on its main menu and export the screen as an SVG."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        paths = Paths(config=root / "config", data=root / "data", cache=root / "cache", logs=root / "logs")
        with Store(paths.database, ADAPTERS) as store:
            app = KazeApp(paths, Settings(), {}, store, root / "worker.pyz", start=lambda _paths: _Idle())
            async with app.run_test(size=(cols, rows)) as pilot:
                if not isinstance(app.screen, MainMenu):
                    raise SystemExit("The app did not open on the main menu.")
                await pilot.pause(0.5)
                return app.export_screenshot(title="Kazé")


def page(svg: str, size: Size, cols: int, rows: int, *, frame: bool) -> str:
    """An HTML page of exactly the image size that holds the SVG."""
    if frame:
        background = FRAME_FILL_RE.search(svg)
    else:
        # Keep only the terminal area, and take its background color for the whole page.
        terminal = TERMINAL_RE.search(svg)
        if terminal is None:
            raise SystemExit("The SVG has no terminal area. Did the Textual export change?")
        view_box = f'viewBox="{terminal[1]} {terminal[2]} {cols * CELL_WIDTH:.1f} {rows * CELL_HEIGHT:.1f}"'
        svg = VIEW_BOX_RE.sub(view_box, svg, count=1)
        background = FILL_RE.search(svg, terminal.end())
    if background is None:
        raise SystemExit("The SVG has no background color. Did the Textual export change?")

    style = (
        f"html,body{{margin:0;width:{size.width}px;height:{size.height}px;background:{background[1]};overflow:hidden}}"
        f"svg{{display:block;width:{size.width}px;height:{size.height}px}}"
    )
    return f'<!doctype html><meta charset="utf-8"><style>{style}</style>{svg}'


def render(html: str, size: Size, chrome: Path, output: Path) -> None:
    """Screenshot the page with a headless browser."""
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "page.html"
        source.write_text(html, encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        command = [
            str(chrome),
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            f"--user-data-dir={Path(tmp) / 'profile'}",  # A running browser does not take over the job.
            f"--window-size={size.width},{size.height}",
            "--virtual-time-budget=15000",  # Gives the font time to load.
            f"--screenshot={output.resolve()}",
            source.as_uri(),
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not output.is_file():
        raise SystemExit(f"The browser failed with code {result.returncode}:\n{result.stderr.strip()}")


def png_size(path: Path) -> Size:
    """Read the size from the header of a PNG file."""
    width, height = struct.unpack(">II", path.read_bytes()[16:24])
    return Size(width, height)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render a screenshot of the Kazé home menu as a PNG.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="PNG file to write (default: %(default)s)")
    parser.add_argument("--size", type=parse_size, default=Size(1280, 640), help="image size (default: 1280x640)")
    parser.add_argument("--rows", type=int, default=31, help="terminal rows; 30 or more show the logo (default: 31)")
    parser.add_argument(
        "--frame",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="draw the window frame and its title bar (default: no frame)",
    )
    parser.add_argument("--chrome", type=Path, help="browser to render with (default: find one)")
    args = parser.parse_args()

    size: Size = args.size
    rows: int = args.rows
    frame: bool = args.frame
    output: Path = args.output
    chrome: Path = args.chrome or find_chrome()

    cols = columns(size, rows, frame=frame)
    svg, _ = convert(asyncio.run(capture(cols, rows)))
    render(page(svg, size, cols, rows, frame=frame), size, chrome, output)

    if (actual := png_size(output)) != size:
        raise SystemExit(f"{output} is {actual.width}x{actual.height}, not {size.width}x{size.height}.")
    print(f"Wrote {output} ({size.width}x{size.height}, {cols}x{rows} terminal, {'with' if frame else 'no'} frame).")


if __name__ == "__main__":
    main()
