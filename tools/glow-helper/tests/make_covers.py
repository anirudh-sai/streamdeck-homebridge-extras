#!/usr/bin/env python3
"""Writes the synthetic test covers (tests/covers/*.png, some also as .jpg, through sips).

Each cover is drawn to exercise one kind of cover the glow treats specially: solid colours,
black with a JPEG cast, navy, pastel, neutral, four corners, a figure row, a rainbow, stripes,
accents on black … They are generated (no album artwork in the repository). Run once; the
files are committed, so the golden test does not depend on this script's drawing staying the
same.

    python3 tests/make_covers.py [name ...]
"""

import colorsys
import math
import random
import struct
import subprocess
import sys
from pathlib import Path

SIZE = 300
OUT = Path(__file__).resolve().parent / "covers"


def write_bmp(path: Path, pixel) -> None:
    """A 24-bit BMP of SIZE x SIZE, pixel(x, y) -> (r, g, b) with x, y in 0-1 from the top left."""
    row_pad = (4 - (SIZE * 3) % 4) % 4
    rows = []
    for j in range(SIZE - 1, -1, -1):  # BMP rows go bottom up
        y = (j + 0.5) / SIZE
        row = bytearray()
        for i in range(SIZE):
            r, g, b = (max(0, min(255, int(round(c)))) for c in pixel((i + 0.5) / SIZE, y))
            row += bytes((b, g, r))
        rows.append(bytes(row) + b"\0" * row_pad)
    data = b"".join(rows)
    header = struct.pack("<2sIHHI", b"BM", 54 + len(data), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, SIZE, SIZE, 1, 24, 0, len(data), 2835, 2835, 0, 0)
    path.write_bytes(header + info + data)


def hsv(h, s, v):
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, s, v)
    return (r * 255, g * 255, b * 255)


def mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def disc(x, y, cx, cy, r):
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def box(x, y, x0, y0, x1, y1):
    return x0 <= x < x1 and y0 <= y < y1


BLACK, WHITE = (0, 0, 0), (255, 255, 255)


def noise(seed):
    rnd = random.Random(seed)
    table = [[rnd.random() for _ in range(64)] for _ in range(64)]
    return lambda x, y: table[int(y * 63.99)][int(x * 63.99)]


N1 = noise(1)
N2 = noise(2)

COVERS = {
    # One strong colour.
    "solid-red": lambda x, y: (220, 20, 30),
    "solid-navy": lambda x, y: (12, 24, 70),
    "solid-lime": lambda x, y: hsv(80, 0.9, 0.9),
    "solid-yellow": lambda x, y: hsv(52, 0.95, 0.98),
    "solid-violet": lambda x, y: hsv(275, 0.8, 0.7),
    # Black covers: a faint magenta cast (as a black JPEG), gold lettering in the middle.
    "black-cast-gold": lambda x, y: (hsv(30, 0.75, 0.75) if box(x, y, 0.15, 0.35, 0.85, 0.55) and N1(x, y) > 0.3
                                     else hsv(320 + 20 * N2(x, y), 0.5, 0.03 + 0.06 * N1(x, y))),
    "all-black": lambda x, y: BLACK,
    "black-white": lambda x, y: WHITE if disc(x, y, 0.5, 0.5, 0.3) else BLACK,
    # A dark cover with small bright accents.
    "dark-accents": lambda x, y: (hsv(200, 1, 1) if disc(x, y, 0.2, 0.3, 0.05) else
                                  hsv(15, 1, 1) if disc(x, y, 0.75, 0.7, 0.06) else
                                  hsv(120, 1, 0.9) if disc(x, y, 0.5, 0.85, 0.04) else (8, 8, 10)),
    # Maroon-black background with a red figure.
    "maroon-red": lambda x, y: hsv(355, 1, 0.9) if disc(x, y, 0.5, 0.45, 0.2) else hsv(350, 0.6, 0.12),
    # Deep navy with a sky blue moon.
    "navy-sky": lambda x, y: hsv(200, 0.6, 0.95) if disc(x, y, 0.65, 0.3, 0.15) else hsv(228, 0.85, 0.18),
    # Pastel: cream sleeve with soft blobs.
    "pastel": lambda x, y: (hsv(330, 0.3, 1) if disc(x, y, 0.3, 0.4, 0.15) else
                            hsv(190, 0.3, 1) if disc(x, y, 0.7, 0.6, 0.15) else hsv(40, 0.12, 0.98)),
    # Neutral greys.
    "grey": lambda x, y: (int(90 + 100 * x),) * 3,
    # White sleeve, small red title.
    "white-red-title": lambda x, y: (200, 20, 30) if box(x, y, 0.2, 0.08, 0.8, 0.16) else (248, 248, 246),
    # Four distinct corners.
    "quadrants": lambda x, y: (hsv(0, 1, 0.9) if x < 0.5 and y < 0.5 else hsv(120, 1, 0.8) if y < 0.5 else
                               hsv(220, 1, 0.9) if x < 0.5 else hsv(55, 1, 1)),
    # A white cover with a row of figures in their own colours.
    "figure-row": lambda x, y: (hsv(int(x * 5) * 72, 1, 0.9) if 0.35 < y < 0.75 and (x * 5) % 1 > 0.3 else WHITE),
    # A full rainbow across the cover.
    "rainbow": lambda x, y: hsv(x * 300, 1, 1) if 0.3 < y < 0.7 else BLACK,
    # A prism's thin rainbow on black (a dark cover drawn as a rainbow).
    "prism": lambda x, y: hsv((x - 0.1) / 0.8 * 280, 1, 1) if 0.45 < y < 0.55 and 0.1 < x < 0.9 else BLACK,
    # A stripe down the left edge.
    "left-stripe": lambda x, y: hsv(140, 1, 0.8) if x < 0.08 else hsv(25, 0.9, 0.9),
    # Gradients.
    "blue-purple": lambda x, y: hsv(220 + 70 * x, 0.9, 0.8),
    "sunset": lambda x, y: hsv(10 + 40 * (1 - y), 1, 1) if y < 0.6 else mix(hsv(10, 1, 0.5), BLACK, (y - 0.6) / 0.4),
    "field-sky": lambda x, y: hsv(205, 0.7, 0.95) if y < 0.5 else hsv(100, 0.8, 0.6),
    # Teal with a yellow sun.
    "teal-yellow": lambda x, y: hsv(55, 1, 1) if disc(x, y, 0.5, 0.5, 0.18) else hsv(178, 0.9, 0.6),
    # A raspberry title on black and white.
    "raspberry": lambda x, y: (hsv(338, 0.85, 0.85) if box(x, y, 0.1, 0.8, 0.9, 0.9) else
                               WHITE if x > 0.5 else BLACK),
    # A crimson stripe across grey.
    "crimson-stripe": lambda x, y: hsv(348, 0.9, 0.8) if 0.45 < y < 0.55 else (120, 120, 120),
    # A muted sepia tint over everything (a cast cover).
    "sepia": lambda x, y: hsv(32, 0.18 + 0.05 * N1(x, y), 0.35 + 0.5 * y),
    # Split left / right.
    "split": lambda x, y: hsv(30, 1, 1) if x < 0.5 else hsv(200, 1, 0.9),
    # Seeded colourful noise (busy artwork).
    "busy": lambda x, y: hsv(360 * N1(x, y), 0.5 + 0.5 * N2(x, y), 0.3 + 0.7 * N1(y, x)),
    # A photo-like face: warm skin tones on a blue background.
    "portrait": lambda x, y: (hsv(22, 0.45, 0.85) if disc(x, y, 0.5, 0.45, 0.25) else
                              hsv(28, 0.6, 0.3) if disc(x, y, 0.5, 0.2, 0.25) else hsv(210, 0.55, 0.6)),
    # A thin bright ring on black (light only where the colour is).
    "ring": lambda x, y: (hsv(190, 1, 1) if 0.27 < math.hypot(x - 0.5, y - 0.5) < 0.3 else (4, 4, 6)),
}

# These also go through JPEG (sips), for the casts and blur a real cover has.
AS_JPEG = ["black-cast-gold", "navy-sky", "dark-accents", "pastel", "busy", "portrait", "ring", "sunset"]


def sips(src: Path, fmt: str, out: Path, *extra: str) -> None:
    subprocess.run(["/usr/bin/sips", "-s", "format", fmt, *extra, str(src), "--out", str(out)],
                   check=True, capture_output=True)


def main() -> None:
    """All covers, or only those named on the command line (the others left as they are)."""
    OUT.mkdir(exist_ok=True)
    only = set(sys.argv[1:])
    for name, draw in COVERS.items():
        if only and name not in only:
            continue
        bmp = OUT / f"{name}.bmp"
        write_bmp(bmp, draw)
        if name in AS_JPEG:
            sips(bmp, "jpeg", OUT / f"{name}-jpeg.jpg", "-s", "formatOptions", "70")
        sips(bmp, "png", OUT / f"{name}.png")
        bmp.unlink()
    print(f"{len(COVERS) + len(AS_JPEG)} covers in {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
