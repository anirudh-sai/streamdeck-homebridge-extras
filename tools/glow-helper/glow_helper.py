#!/usr/bin/env python3
"""Glow helper: turns an Apple Music cover into the desk's album glow (the Table strip's 50
segments, and the colours of the other lights that follow the cover).

Runs beside the Now Playing helper (tools/nowplaying-helper), as its own launchd agent. The helper sends each new cover here
over a Unix socket and applies what comes back; this process has no network access to devices
and holds no credentials. It reloads itself when this file changes (after checking it compiles),
so a change to the glow needs no restart of anything.

    POST /render   body: the cover's image bytes  -> {"states", "pinned", "palette", "lights", "engine"}
    GET  /health   -> {"engine": "<version>"}
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import py_compile
import struct
import sys
from pathlib import Path

from aiohttp import web

ENGINE_VERSION = "1.13.3"

LOG = logging.getLogger("glow")

STRIP_SEGMENTS = 50  # the light strip's segments (numbered 0-49)
ALBUM_SIZE = 48  # the cover is read at this size (pixels a side)
ALBUM_MOTION = False  # (no sway: the glow changes only with the cover)
ALBUM_DRIFT_SWING = 0.12


def _cover_pixels(data: bytes):
    """The cover as [(x 0-1, r, g, b)]."""
    return [(x, r, g, b) for x, _, r, g, b in _cover_pixels_xy(data)]


def _cover_pixels_xy(data: bytes):
    """The cover as [(x 0-1, y 0-1 top to bottom, r, g, b)], a pastel cover's colours lifted."""
    return pastel_lift(_raw_cover_pixels(data))


def _raw_cover_pixels(data: bytes, size: int = None):
    """The cover as [(x 0-1, y 0-1 top to bottom, r, g, b)], through macOS sips (-> small BMP)."""
    size = size or ALBUM_SIZE
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "cover"
        out = Path(tmp) / "cover.bmp"
        src.write_bytes(data)
        subprocess.run(
            ["/usr/bin/sips", "-s", "format", "bmp", "-z", str(size), str(size), str(src), "--out", str(out)],
            check=True, capture_output=True, timeout=10,
        )
        bmp = out.read_bytes()
    offset = struct.unpack_from("<I", bmp, 10)[0]
    width, height, _, bpp = struct.unpack_from("<iiHH", bmp, 18)
    step = bpp // 8
    if step not in (3, 4):
        raise ValueError(f"unexpected BMP depth {bpp}")
    stride = (width * step + 3) & ~3
    pixels = []
    rows = abs(height)
    for row in range(rows):
        base = offset + row * stride
        # BMP rows run bottom up unless the height is negative.
        y = (row + 0.5) / rows if height < 0 else 1 - (row + 0.5) / rows
        for col in range(width):
            b, g, r = bmp[base + col * step: base + col * step + 3]
            pixels.append(((col + 0.5) / width, y, r, g, b))
    return pixels


PALE_SHARE = 0.6    # a cover this much pale (bright, faintly tinted) ..
PALE_V, PALE_S = 0.75, 0.3
PALE_APART = 12     # .. has its colours read against its background: this far from it (Lab) is a colour,
PALE_LIFT = 0.6     # .. lifted to at least this saturation (its own hue); the background a soft white
PALE_MIN_S = 0.06   # (a pixel this grey has no hue to lift)
PALE_SOFT_S = 0.03   # (below a tint's least saturation: the cream is no colour of its own)
PALE_VIVID = 0.01    # .. and only on a cover with less than this share of vivid colour (a pastel cover)


def pastel_cover(pixels: list):
    """Whether this is a pastel cover: mostly pale, with no vivid colour of its own."""
    hsv = [_hsv(r, g, b) for _, _, r, g, b in pixels]
    pale = sum(1 for _, s_, v in hsv if v >= PALE_V and s_ < PALE_S)
    vivid = sum(1 for _, s_, v in hsv if s_ >= 0.4 and v >= 0.4)
    return bool(pixels) and pale >= PALE_SHARE * len(pixels) and vivid < PALE_VIVID * len(pixels)


def pastel_lift(pixels: list) -> list:
    """A pale cover (a cream sleeve with pastel shapes): its colours are measured against the
    background, not against grey, so a mint or a lavender a little more coloured than the cream
    counts as the colour it is, and the cream itself as white."""
    import colorsys
    if not pastel_cover(pixels):
        return pixels
    hsv = [_hsv(r, g, b) for _, _, r, g, b in pixels]
    pale = [i for i, (_, s_, v) in enumerate(hsv) if v >= PALE_V and s_ < PALE_S]
    labs = [_lab(r, g, b) for _, _, r, g, b in pixels]
    # The background: the pale pixels' median colour.
    bg = tuple(sorted(labs[i][d] for i in pale)[len(pale) // 2] for d in range(3))
    out = []
    lifted = 0
    for (x, y, r, g, b), lab, (h, s_, v) in zip(pixels, labs, hsv):
        apart = sum((a - c) ** 2 for a, c in zip(lab, bg)) ** 0.5
        if apart < PALE_APART:
            s_ = min(s_, PALE_SOFT_S)
        elif s_ >= PALE_MIN_S and v >= 0.3:
            s_ = max(s_, PALE_LIFT)
            lifted += 1
        else:
            out.append((x, y, r, g, b))
            continue
        rr, gg, bb = colorsys.hsv_to_rgb(h / 360, s_, v)
        out.append((x, y, round(rr * 255), round(gg * 255), round(bb * 255)))
    return out


def _lab(r, g, b):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = lin(r), lin(g), lin(b)
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def _hsv(r, g, b):
    import colorsys

    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return h * 360, s, v


ACCENT_HUE_STEP = 30  # accents are found per this many degrees of hue
ACCENT_SHARE = 0.004  # an accent covers at least this share of the cover
ACCENT_DARK_PIXELS = 4  # .. or, on a dark cover, this many pixels
UNDER_ACCENT_SHIFT = 1  # a dark cover's accent under the desk: this many segments further left


def _hotspot(places: list) -> tuple:
    """Where a colour mostly sits on the cover: the middle of its largest patch (on a 3 x 3 grid),
    not the average of all its spots (two spots in opposite corners would average to the middle,
    or to the wrong side)."""
    if not places:
        return 0.5, 0.5
    cells = {}
    for x, y in places:
        cells.setdefault((min(int(x * 3), 2), min(int(y * 3), 2)), []).append((x, y))
    best = max(cells.values(), key=len)
    return sum(p[0] for p in best) / len(best), sum(p[1] for p in best) / len(best)


GOLD_FROM, GOLD_TO = 32, 62  # a cover's gold / yellow ..
BROWN_V = 0.45               # .. takes in a warm colour this dark (its shade), not shown as orange


def cover_palette(data: bytes, most: int = 8) -> list:
    """The cover's dominant colours, as light colours: [{hue, sat, weight, x}], 3-6 of them
    (fewer only when the cover has fewer), x being where the colour sits across the cover."""
    pixels_xy = _cover_pixels_xy(data)
    pixels = [(x, r, g, b) for x, _, r, g, b in pixels_xy]
    points = [(_lab(r, g, b), x, (r, g, b), y) for x, y, r, g, b in pixels_xy]
    # k-means in Lab, started from spread-out pixels (deterministic: the same cover, the same colours).
    k = 10
    centres = [points[0][0]]
    while len(centres) < k:
        far = max(points, key=lambda p: min(sum((a - c) ** 2 for a, c in zip(p[0], cen)) for cen in centres))
        centres.append(far[0])
    for _ in range(10):
        groups = [[] for _ in centres]
        for p in points:
            i = min(range(len(centres)), key=lambda j: sum((a - c) ** 2 for a, c in zip(p[0], centres[j])))
            groups[i].append(p)
        centres = [
            tuple(sum(p[0][d] for p in grp) / len(grp) for d in range(3)) if grp else centres[i]
            for i, grp in enumerate(groups)
        ]
    clusters = []
    for grp in groups:
        if not grp:
            continue
        r = sum(p[2][0] for p in grp) / len(grp)
        g = sum(p[2][1] for p in grp) / len(grp)
        b = sum(p[2][2] for p in grp) / len(grp)
        h, s, v = _hsv(r, g, b)
        clusters.append({
            "lab": _lab(r, g, b), "hue": h, "s": s, "v": v,
            "weight": len(grp) / len(points),
            **dict(zip(("x", "y"), _hotspot([(p[1], p[3]) for p in grp]))),
        })
    # Colours that work as light: no near-black or grey; a cover mostly white keeps white.
    shadowed = sum(1 for _, _, r, g, b in pixels_xy
                   if _hsv(r, g, b)[2] < 0.18 or shadow(*_hsv(r, g, b)[1:])) >= SHADOW_COVER * len(pixels_xy)
    vivid = [c for c in clusters if c["v"] >= 0.2 and c["s"] >= 0.25 and c["weight"] >= 0.03
             and not (shadowed and shadow(c["s"], c["v"]))]
    light = sum(c["weight"] for c in clusters if c["s"] < 0.25 and c["v"] >= 0.55)
    if light >= 0.25:
        whites = [c for c in clusters if c["s"] < 0.25 and c["v"] >= 0.55]
        vivid.append({
            "lab": (95, 0, 0), "hue": 0, "s": 0.0, "v": 1.0, "white": True, "weight": light,
            "x": sum(c["x"] * c["weight"] for c in whites) / light,
            "y": sum(c["y"] * c["weight"] for c in whites) / light,
        })
    # A muted tint over much of the cover (a blue-toned photo): its colour, though no part of it
    # is vivid, when it is one coherent hue and outweighs the vivid colours (as Apple's own
    # background shows it).
    import math as _m

    muted = [c for c in clusters if CAST_MIN_S <= c["s"] < 0.25 and c["v"] >= 0.12]
    cast_w = sum(c["weight"] for c in muted)
    tinted_cover = False
    vivid_w = sum(c["weight"] for c in vivid if not c.get("white"))
    # (Only beside vivid colours: a black or grey cover with a faint cast stays neutral.)
    if muted and vivid_w > 0 and cast_w >= CAST_SHARE and cast_w >= 1.3 * vivid_w:
        vx = sum(_m.cos(_m.radians(c["hue"])) * c["weight"] for c in muted)
        vy = sum(_m.sin(_m.radians(c["hue"])) * c["weight"] for c in muted)
        cast_hue = _m.degrees(_m.atan2(vy, vx)) % 360
        new_hue = all(min(abs(c["hue"] - cast_hue), 360 - abs(c["hue"] - cast_hue)) >= 40 for c in vivid if not c.get("white"))
        if _m.hypot(vx, vy) / cast_w >= 0.8 and new_hue:
            # Beside it only the cover's truly vivid colours, and no accents (its soft skin tones
            # would show as red).
            vivid = [c for c in vivid if c.get("white") or c["s"] >= 0.45]
            tinted_cover = True
            vivid.append({
                "lab": (60, 0, 0), "hue": cast_hue, "s": 0.6, "v": 1.0,
                "weight": cast_w, "cast": True,
                "x": sum(c["x"] * c["weight"] for c in muted) / cast_w,
                "y": sum(c["y"] * c["weight"] for c in muted) / cast_w,
            })
    # Small but strong accents (a sunset, a logo, a title): kept, as the cover's eye-catchers.
    # Each hue on its own (a big blue sky must not hide a small orange sunset): the strongest
    # pixels grouped by hue, up to two accents the colours above do not already have.
    import math

    strong_all = [(x, r, g, b, y, _hsv(r, g, b)) for x, y, r, g, b in pixels_xy]
    strong = [p for p in strong_all if p[5][1] >= 0.45 and p[5][2] >= 0.4]
    # On a dark cover a small spot of colour (a red drop) is an accent from a few pixels.
    dark_cover = sum(1 for p in strong_all if p[5][2] < 0.18) >= DARK_COVER_SHARE * len(pixels)
    accent_least = min(ACCENT_SHARE * len(pixels), ACCENT_DARK_PIXELS) if dark_cover else ACCENT_SHARE * len(pixels)
    bins = {}
    for p in strong:
        bins.setdefault(int(p[5][0] // ACCENT_HUE_STEP) % (360 // ACCENT_HUE_STEP), []).append(p)
    added = 0
    for group in sorted(bins.values(), key=len, reverse=True):
        if tinted_cover or added >= 3 or len(group) < accent_least:
            break
        ang = math.atan2(sum(math.sin(math.radians(p[5][0])) for p in group), sum(math.cos(math.radians(p[5][0])) for p in group))
        hue = math.degrees(ang) % 360
        if any(c.get("s", 0) >= 0.25 and min(abs(c["hue"] - hue), 360 - abs(c["hue"] - hue)) < 30 for c in vivid):
            continue
        r = sum(p[1] for p in group) / len(group)
        g = sum(p[2] for p in group) / len(group)
        b = sum(p[3] for p in group) / len(group)
        vivid.append({
            "lab": _lab(r, g, b), "hue": hue, "s": 1.0, "v": 1.0,
            "weight": max(0.12, len(group) / len(pixels)), "accent": True, "share": len(group) / len(pixels),
            **dict(zip(("x", "y"), _hotspot([(p[0], p[4]) for p in group]))),
        })
        added += 1
    if not vivid and shadowed:
        # A black (or shadow-toned) cover with a small coloured figure: the figure's colours, by
        # hue, even when each is only a few pixels.
        figure = {}
        for p in strong_all:
            if p[5][1] >= 0.3 and p[5][2] >= 0.3:
                figure.setdefault(int(((p[5][0] + 15) % 360) // 30), []).append(p)
        for group in sorted(figure.values(), key=len, reverse=True)[:3]:
            if len(group) < 4:
                break
            ang = math.atan2(sum(math.sin(math.radians(p[5][0])) for p in group), sum(math.cos(math.radians(p[5][0])) for p in group))
            r = sum(p[1] for p in group) / len(group)
            g = sum(p[2] for p in group) / len(group)
            b = sum(p[3] for p in group) / len(group)
            vivid.append({
                "lab": _lab(r, g, b), "hue": math.degrees(ang) % 360, "s": 1.0, "v": 1.0,
                "weight": len(group) / len(pixels), "accent": True, "share": len(group) / len(pixels),
                **dict(zip(("x", "y"), _hotspot([(p[0], p[4]) for p in group]))),
            })
    if not vivid:
        # A dark cover: its colours even when dark (the light shows them bright).
        vivid = [c for c in clusters if c["v"] >= 0.06 and c["s"] >= 0.25 and c["weight"] >= 0.03
                 and not (shadowed and shadow(c["s"], c["v"]))]
    if not vivid:
        # Only black, white and grey on the cover: its biggest tones, soft.
        vivid = sorted(clusters, key=lambda c: -c["weight"])[:3]
    # Near-identical colours become one.
    merged = []
    for c in sorted(vivid, key=lambda c: -c["weight"]):
        twin = next((m for m in merged if sum((a - b) ** 2 for a, b in zip(m["lab"], c["lab"])) < 15 ** 2), None)
        if twin:
            total = twin["weight"] + c["weight"]
            twin["x"] = (twin["x"] * twin["weight"] + c["x"] * c["weight"]) / total
            twin["y"] = (twin["y"] * twin["weight"] + c["y"] * c["weight"]) / total
            twin["weight"] = total
        else:
            merged.append(dict(c))
    # Shades of one hue become one colour too (a big glow each, as Apple's backgrounds have).
    def same_hue(a, b):
        if a.get("white") or b.get("white") or min(a["s"], b["s"]) < 0.25:
            return False
        return min(abs(a["hue"] - b["hue"]), 360 - abs(a["hue"] - b["hue"])) < 25

    grouped = []
    for c in merged:
        twin = next((m for m in grouped if same_hue(m, c)), None)
        if twin:
            total = twin["weight"] + c["weight"]
            for key in ("x", "y"):
                twin[key] = (twin[key] * twin["weight"] + c[key] * c["weight"]) / total
            twin["weight"] = total
        else:
            grouped.append(dict(c))
    # A warm colour in shadow (brick, wood, a brown: hue below gold, dark) beside the cover's
    # bright gold is that gold in shade: as light it would be a strong orange the cover lacks.
    golds = [c for c in grouped if not c.get("white") and GOLD_FROM <= c["hue"] <= GOLD_TO
             and c["s"] >= 0.25 and c.get("v", 1.0) >= BROWN_V + 0.15]
    if golds:
        kept = []
        for c in grouped:
            hue = c["hue"] % 360
            if (not c.get("white") and not c.get("accent") and (hue < GOLD_FROM or hue >= 350)
                    and c.get("v", 1.0) < BROWN_V and c["s"] >= 0.25):
                gold = max(golds, key=lambda m: m["weight"])
                total = gold["weight"] + c["weight"]
                for key in ("x", "y"):
                    gold[key] = (gold[key] * gold["weight"] + c[key] * c["weight"]) / total
                gold["weight"] = total
            else:
                kept.append(c)
        grouped = kept
    merged = sorted(grouped, key=lambda c: -c["weight"])[:min(most, 5)]
    LOG.debug("Cover clusters: %s", ", ".join(f"h{round(c['hue'])} s{c['s']:.2f} v{c['v']:.2f} {c['weight']:.0%}" for c in clusters))
    total = sum(c["weight"] for c in merged) or 1
    # How much of the cover is lit (not near black): a mostly dark cover glows dimmer.
    lit = sum(1 for _, r, g, b in pixels if max(r, g, b) >= 0.3 * 255) / max(len(pixels), 1)
    return [
        {
            "hue": round(c["hue"]) % 360,
            # A little more saturation reads better as light; greys stay soft.
            # Below full saturation the strip mixes in its white LEDs and colours wash out (a
            # green turns mint): real colours at full saturation, softer ones toward it, greys soft.
            # Muted colours stay muted (a sage or silver-green is not gold): only strong ones go
            # to full saturation.
            # A near-grey (a black cover's faint cast) is no colour: shown would be a pink or a tan.
            "sat": 0 if c.get("white") or light_sat(c["s"], c.get("v", 1.0)) < PALETTE_MIN_SAT else light_sat(c["s"], c.get("v", 1.0)),
            "weight": c["weight"] / total,
            "x": c["x"],
            "y": c["y"],
            "lit": round(lit, 3),
            "accent": bool(c.get("accent")),
            "cast": bool(c.get("cast")),
            "share": round(c.get("share", c["weight"]), 4),
        }
        for c in merged
    ]


FIELD_BANDS = 16  # the cover is read in this many columns, for each half
EDGE_ROWS = 8  # and its left and right edges in this many rows, for the legs


def _light_colour(r, g, b):
    """An RGB colour as the strip shows it best: full saturation for real colours."""
    h, s_, v = _hsv(r, g, b)
    if s_ >= 0.4:
        sat = 100
    elif s_ >= 0.2:
        sat = round(70 + (s_ - 0.2) / 0.2 * 30)
    else:
        sat = 0  # grey and white: white light
    return {"hue": round(h) % 360, "sat": sat}


def _band_colour(pixels):
    """A column's colour: its strongest hue (pixels weighted by how vivid they are, sorted into
    30° slices so different hues are never averaged into mud); white when it has none."""
    slices = {}
    for r, g, b in pixels:
        h, s_, v = _hsv(r, g, b)
        score = s_ * v
        if s_ >= 0.2 and v >= 0.12:
            key = int(h // 30) % 12
            entry = slices.setdefault(key, [0.0, 0.0, 0.0, 0.0])
            entry[0] += score
            entry[1] += r * score
            entry[2] += g * score
            entry[3] += b * score
    if slices:
        best = max(slices.values(), key=lambda e: e[0])
        # A column with only a trace of colour in a mostly light area: white.
        if best[0] >= 0.04 * len(pixels):
            return _light_colour(best[1] / best[0], best[2] / best[0], best[3] / best[0])
    bright = [p for p in pixels if max(p) >= 140]
    return {"hue": 0, "sat": 0} if len(bright) >= 0.3 * len(pixels) else None


EASE_DRIFT = (10, 10, 8)  # most a segment moves in one drift step: hue degrees, saturation, brightness
EASE_NEW_COVER = (60, 45, 40)  # and in the first step to a new cover


def ease_states(previous: list, target: list, limits: tuple) -> list:
    """Each segment moved from its previous colour toward its target by at most the limits, so
    the light changes smoothly instead of flashing."""
    if not previous or len(previous) != len(target):
        return target
    hue_step, sat_step, v_step = limits

    def toward(a, b, step):
        return b if abs(b - a) <= step else a + (step if b > a else -step)

    out = []
    for (h0, s0, v0, *rest), (h1, s1, v1, *_) in zip(previous, target):
        if s0 == 0 or s1 == 0:
            h = h1  # white has no hue to turn from
        else:
            d = (h1 - h0 + 540) % 360 - 180
            h = round(h0 + max(-hue_step, min(hue_step, d))) % 360
        out.append([h, toward(s0, s1, sat_step), toward(v0, v1, v_step), *(rest or [0])])
    return out


SHADOW_V = 0.3   # a colour this dark ..
SHADOW_S = 0.4   # .. and this muted is the cover's black (a maroon-black background), not a colour


MAP_DARK_PALETTE = 0.18  # (as MAP_DARK, for the palette)


SHADOW_COVER = 0.75  # a cover this much black and shadow has its shadows read as black


def shadow(s_: float, v: float) -> bool:
    return v < SHADOW_V and s_ < SHADOW_S


def cover_map(data: bytes) -> dict:
    """The cover's pixels as (x, y, hue, sat, value), x and y 0-1 from its top left: the desk is
    drawn from it place by place. On a cover mostly black and shadow (a maroon-black background),
    its dark, muted pixels read as black."""
    out = [(x, y, *_hsv(r, g, b)) for x, y, r, g, b in _cover_pixels_xy(data)]
    if out and sum(1 for *_, s_, v in out if v < 0.18 or shadow(s_, v)) >= SHADOW_COVER * len(out):
        out = [(x, y, h, s_, 0.17 if shadow(s_, v) and v >= 0.18 else v) for x, y, h, s_, v in out]
    return {"pixels": out}


MAP_DARK = 0.18  # pixels darker than this are the cover's black: the light dims there
MAP_GREY = 0.18  # less saturated than this: white or grey
MAP_WINDOW = 0.13  # each segment reads the cover this far either side of its place (of the width)


CAST_MIN_S = 0.07  # a muted tint at least this saturated (as the cover's pixels) can be its colour
CAST_SHARE = 0.35  # .. when it covers this much of the cover
PALETTE_MIN_SAT = 25  # a cover colour less saturated than this (for the lights) counts as grey
DEEP_V = 0.012   # a dark pixel this bright or more ..
DEEP_SAT = 0.5   # .. and this saturated is a deep colour (a navy background), not black
BLEND_REACH = 110 # colours further apart on the wheel than this never blend
BACK_BLEND = 2   # the run behind the monitor blends each segment with this many either side
MAP_MIN_SAT = 55  # a coloured segment's least saturation


def light_sat(s_: float, v: float) -> int:
    """A cover colour's saturation for the lights. Strong colours full; deep, dark colours full
    too (a dark slate blue is a deep blue, as Apple's background shows it; the lights cannot be
    dark, only less saturated, which would make it pale); light muted colours (a sage, a silver
    green) stay soft."""
    if s_ >= 0.55 or (v < 0.6 and s_ >= 0.25):
        return 100
    return round(min(100, s_ * 150))


def map_colour(pixels: list, palette: list, x0: float, x1: float, y0: float, y1: float, narrow: bool = False) -> dict:
    """The colour of one window of the cover, from its own pixels: the strongest hue there (by
    how many pixels and how vivid), at the saturation it has there; a window that is mostly white
    or grey is a soft neutral; black dims it."""
    import math

    bins = [0.0] * 12
    members = [[] for _ in range(12)]
    dark = grey = total = 0.0
    for x, y, h, s_, v in pixels:
        if not (x0 <= x < x1 and y0 <= y < y1):
            continue
        total += 1
        if v < MAP_DARK and not (v >= DEEP_V and s_ >= DEEP_SAT):
            dark += 1
        elif s_ < MAP_GREY:
            grey += 1
        else:
            b = int(h // 30) % 12
            # By how much of the window a colour covers (a dark blue face counts as much as a
            # bright red background around it), a little more for vivid ones.
            bins[b] += s_ * (0.9 if v < MAP_DARK else 0.4 + v)  # a deep navy counts as a colour
            members[b].append((h, s_, v))
    if total == 0:
        return {"hue": 0, "sat": 0, "v": 0}
    lit = max(0.0, 1 - WINDOW_DARK_DIM * dark / total)
    best = max(range(12), key=lambda b: bins[b] + 0.5 * (bins[(b - 1) % 12] + bins[(b + 1) % 12]))
    group = members[best] if narrow else members[best] + members[(best - 1) % 12] + members[(best + 1) % 12]
    strength = sum(s_ for _, s_, _ in group) / total  # how much of the window is this colour
    if strength < MAP_MIN_COLOUR or not group:
        return {"hue": 0, "sat": 0, "v": round(100 * lit), "empty": True}
    hue = math.degrees(math.atan2(sum(math.sin(math.radians(h)) * s_ for h, s_, _ in group),
                                  sum(math.cos(math.radians(h)) * s_ for h, s_, _ in group))) % 360
    mean_s = sum(s_ for _, s_, _ in group) / len(group)
    mean_v = sum(v for _, _, v in group) / len(group)
    # How dark the window's colour is (a navy): shown deeper at the end (deep_blue), so the
    # placement itself works with the cover's own hue.
    deep = max(0.0, min(1.0, (DEEP_BLUE_FROM - mean_v) / (DEEP_BLUE_FROM - DEEP_BLUE_FULL)))
    sat = light_sat(mean_s, mean_v)
    # (Not made paler for white around it: at full brightness a paler yellow shows as white.)
    # At full brightness a faint colour reads as white: keep enough of it to show.
    sat = max(sat, MAP_MIN_SAT)
    if 35 <= hue <= 75:
        sat = max(sat, 85)  # a yellow below this shows as white on the strip
    out = {"hue": round(hue), "sat": sat, "v": round(100 * lit)}
    if deep > 0:
        out["deep"] = round(deep, 2)
    return out


def deep_blue(c: dict) -> float:
    """A segment's hue to show: a dark blue (a navy) as a deeper blue, the darker the further
    (at full brightness its own hue shows as a light sky blue)."""
    h = c["hue"]
    t = c.get("deep", 0)
    if t and 190 <= h < DEEP_BLUE_HUE:  # blues only (a dark teal stays teal)
        return h + (DEEP_BLUE_HUE - h) * t
    return h


DEEP_BLUE_HUE = 235    # a dark blue window (a navy) is shown as this deeper blue,
DEEP_BLUE_FROM = 0.35  # from this brightness (of its pixels) down,
DEEP_BLUE_FULL = 0.15  # fully at this and darker

MAP_MIN_COLOUR = 0.06  # a window with less colour than this (of its pixels) is white or grey


COMPANION_ON = False  # a single red cover gets a blue companion (off: only the cover's colours)
COMPANION_WARM = 222  # the companion of a single warm colour (red, orange, pink): a deep blue


def companion_colour(palette: list):
    """For a cover with one colour (besides black, white and grey): the colour to go with it, or
    None. A warm colour (red, orange, magenta) takes a deep blue; a cool one (green, blue) takes a
    deeper shade of itself."""
    # Off: the glow uses only the cover's own colours (and ones next to them), never a new one.
    if not COMPANION_ON:
        return None
    coloured = [c for c in palette if c["sat"] > 0]
    if not coloured:
        return None
    hues = [c["hue"] for c in coloured]
    if max(min(abs(a - b), 360 - abs(a - b)) for a in hues for b in hues) > 40:
        return None  # more than one colour: the cover's own
    hue = coloured[0]["hue"]
    if hue >= 330 or hue <= 20:
        return {"hue": COMPANION_WARM, "sat": 100}
    # Any other single colour (a yellow, an orange, a green): no companion; the cover's own
    # colour and its shades, as Apple's background keeps a yellow cover warm.
    return None


def cover_tint(pixels: list):
    """The tint of a mostly colourless cover (a sepia photo's brown), or None for true black
    and white: the hue its faintly coloured pixels share, if most of them share one."""
    import math

    xs = ys = n = 0.0
    for _, _, h, s_, v in pixels:
        if v >= 0.25 and 0.12 <= s_:
            xs += math.cos(math.radians(h)) * s_
            ys += math.sin(math.radians(h)) * s_
            n += s_
    if n == 0 or n / max(1, len(pixels)) < 0.04:
        return None
    if math.hypot(xs, ys) / n < 0.6:
        return None  # faint colours of every hue: grey, not a tint
    return {"hue": round(math.degrees(math.atan2(ys, xs)) % 360), "sat": 85}


def fill_empty(by_segment: dict, palette: list, pixels: list) -> None:
    """Places reading only the cover's white or grey (its border, its background) take the
    cover's biggest colour, the same on both sides: as Apple's background spreads a cover's
    colours over its whole width, rather than lighting white. A cover without real colour (black
    and white with a small logo) stays neutral."""
    empty = [seg for seg, c in by_segment.items() if c.get("empty")]
    if not empty:
        return
    if not any(c["sat"] > 0 for c in palette) or neutral_cover(palette):
        # A sepia or tinted photo (brown, not true black and white): its tint, as Apple's
        # background warms it to a red-orange. A true black-and-white cover stays white.
        t = cover_tint(pixels)
        if t:
            for seg in empty:
                by_segment[seg] = {"hue": t["hue"], "sat": t["sat"], "v": 100}
        return
    whole = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
    if whole.get("empty") or whole["sat"] == 0:
        # The cover's colours are many small ones (no one hue covers much of it): its biggest
        # colour from the palette instead.
        coloured = sorted((c for c in palette if c["sat"] > 0), key=lambda c: (c.get("accent", False), -c["weight"]))
        if not coloured:
            return
        whole = {"hue": coloured[0]["hue"], "sat": coloured[0]["sat"]}
    fill = {"hue": whole["hue"], "sat": max(whole["sat"], 70)}
    companion = companion_colour(palette)
    if companion:
        # A single-colour cover: its grey and white parts take a companion colour, as Apple's
        # background brings a deep blue to a red cover, rather than more of the same red.
        fill = companion
    for seg in empty:
        by_segment[seg] = {"hue": fill["hue"], "sat": fill["sat"], "v": by_segment[seg].get("v", 100)}


SPOT_SIDE = 0  # a spot lights its place's segment and this many either side
SPOT_PLACES = ("streamdeck", "irblaster", "phonestand")  # the places in view, left to right


def view_spots(highlights: list, positions: dict, landmarks: dict) -> dict:
    """segment -> colour for the accents, at the places in view (Stream Deck, IR blaster, phone
    stand): each at the place nearest where it sits across the cover, left to right. Each spot lights just its place's segment."""
    places = [(name, landmarks[name]) for name in SPOT_PLACES if name in (landmarks or {}) and landmarks[name] in positions]
    if not highlights or not places:
        return {}
    chosen = []
    if True:
        # Each accent at the place nearest where it sits across the cover, left to right as on
        # the cover (never copied to the other side).
        free = list(places)
        for c in sorted(highlights, key=lambda c: -c["weight"]):
            if not free:
                break
            p = min(free, key=lambda p: abs(positions[p[1]] - c["x"]))
            free.remove(p)
            chosen.append((c, p[1]))
    spots = {}
    for c, seg in chosen:
        for s_, v in [(seg, 100)] + [(seg + d, 75) for d in range(-SPOT_SIDE, SPOT_SIDE + 1) if d]:
            if s_ in positions and (s_ not in spots or v == 100):
                spots[s_] = {"hue": c["hue"], "sat": c["sat"], "v": v}
    return spots


ACCENT_RIGHT = 0.6   # an accent this far right on the cover goes to the strip's right end ..
ACCENT_LEFT = 0.4    # .. this far left to its left end; between them it is centred on the IR blaster
ACCENT_SEGMENTS = 2  # each accent lights this many segments, together at the left of the run behind the monitor


ACCENT_COLUMN = 0.25   # a segment shows an accent where its column of the cover has this share of the accent's busiest column
ACCENT_HUE_NEAR = 20   # an accent's pixels: this close in hue, and vivid
ACCENT_MOST = 5        # segments one accent lights at most
ACCENT_MIRROR = 0.08   # an accent centred within this of the middle is drawn symmetrical on the IR blaster


def accent_map(highlights: list, pixels: list, positions: dict, upper, landmarks: dict, palette: list = None) -> dict:
    """segment -> colour for the accents, as the cover shows them: each segment of the run behind
    the monitor lights an accent where that accent is in its column of the cover (any height),
    so a small sun in the middle lights only the IR blaster, a wider one its neighbours too, and
    colour at both sides but not the middle lights the sides with the middle off. An accent in
    the middle is kept symmetrical on the IR blaster."""
    run = sorted((g for g in upper if g in positions), key=lambda g: positions[g])
    if not highlights or not run or not pixels:
        return accent_run(highlights, positions, upper, landmarks)
    xs = [positions[g] for g in run]
    edges = [0.0] + [(a + b) / 2 for a, b in zip(xs, xs[1:])] + [1.0001]
    centre = (landmarks or {}).get("irblaster")
    best = {}
    hues = [k["hue"] for k in (palette or highlights) if k["sat"] > 0]

    def gap(a, b):
        return min(abs(a - b), 360 - abs(a - b))

    for c in highlights:
        # Its pixels: vivid, near its hue, and nearer it than any other colour of the cover.
        mine = [p for p in pixels if p[3] >= 0.4 and p[4] >= 0.35
                and gap(p[2], c["hue"]) <= ACCENT_HUE_NEAR
                and gap(p[2], c["hue"]) <= min(gap(p[2], h) for h in hues)]
        if not mine:
            continue
        counts = [sum(1 for p in mine if edges[i] <= p[0] < edges[i + 1]) for i in range(len(run))]
        peak = max(counts)
        if not peak:
            continue
        # One patch, grown from its busiest column to the busier side while the cover still
        # shows it there, at most ACCENT_MOST wide (an accent stays an accent).
        i0 = counts.index(peak)
        lo = hi = i0
        while hi - lo + 1 < ACCENT_MOST:
            left = counts[lo - 1] if lo > 0 else -1
            right = counts[hi + 1] if hi + 1 < len(run) else -1
            if max(left, right) < ACCENT_COLUMN * peak:
                break
            if right > left:
                hi += 1
            else:
                lo -= 1
        lit = set(range(lo, hi + 1))
        mid = sum(p[0] for p in mine) / len(mine)
        if centre in run and abs(mid - 0.5) <= ACCENT_MIRROR:
            k = run.index(centre)
            lit |= {2 * k - i for i in lit if 0 <= 2 * k - i < len(run)}
        for i in lit:
            if counts[i] >= best.get(run[i], (0, None))[0] or run[i] not in best:
                best[run[i]] = (max(counts[i], 1), c)
    return {g: {"hue": c["hue"], "sat": c["sat"], "v": 100} for g, (_, c) in best.items()}


def accent_run(highlights: list, positions: dict, upper, landmarks: dict) -> dict:
    """segment -> colour for the accents: a few segments at an end of the run behind the monitor,
    the end on the accent's side of the cover (left from the Stream Deck, right from the phone
    stand), each ACCENT_SEGMENTS wide; the rest of the strip keeps the cover's main colours."""
    run = sorted((g for g in upper if g in positions), key=lambda g: positions[g])
    if not highlights or not run:
        return {}
    spots = {}
    # Each accent at the end of its own side of the cover: right of centre on the art, the right
    # end (from the phone stand out); otherwise the left (from the Stream Deck out).
    right = sorted((c for c in highlights if c["x"] >= ACCENT_RIGHT), key=lambda c: -c["x"])
    left = sorted((c for c in highlights if c["x"] < ACCENT_LEFT), key=lambda c: c["x"])
    middle = sorted((c for c in highlights if ACCENT_LEFT <= c["x"] < ACCENT_RIGHT), key=lambda c: -c["weight"])
    centre = (landmarks or {}).get("irblaster")
    if middle and centre in run:
        # In the middle of the cover: centred on the IR blaster, the biggest on it and one either
        # side, each further one around it (one segment either side).
        k = run.index(centre)
        for n, c in enumerate(middle):
            reach = [0, -1, 1] if n == 0 else [-(n + 1), n + 1]
            for d in reach:
                if 0 <= k + d < len(run):
                    spots[run[k + d]] = {"hue": c["hue"], "sat": c["sat"], "v": 100}
    else:
        left = left + sorted(middle, key=lambda c: c["x"])
    for side, mark in ((left, "streamdeck"), (right, "phonestand")):
        seq = run if side is left else run[::-1]
        start = (landmarks or {}).get(mark)
        i = max(0, seq.index(start) - 1) if start in seq else 0
        for c in side:
            for g in seq[i:i + ACCENT_SEGMENTS]:
                spots[g] = {"hue": c["hue"], "sat": c["sat"], "v": 100}
            i += ACCENT_SEGMENTS
    return spots


def neutral_cover(palette: list) -> bool:
    """A black-and-white cover, its only colour a small logo or detail."""
    accents = [c for c in palette if c.get("accent") and c["sat"] > 0]
    main = [c for c in palette if c["sat"] > 0 and not c.get("accent")]
    return not main and sum(c.get("share", 1) for c in accents) < NEUTRAL_ACCENT_SHARE


LEG_EDGE = 0.12  # each leg reads this much of the cover's width at its side


COMPANION_BACK = 0.22   # a single-colour cover's companion fills the back run this far either side of the centre
COMPANION_UNDER = 0.18  # and the run under the desk this far (the cover's colour at both ends)


def companion_share(by_segment: dict, palette: list, positions: dict, upper: set, heights: dict) -> None:
    """A single-colour cover (a red one) does not fill the whole desk with that colour: its
    companion (a deep blue) takes the middle of the back run and of the run under the desk, as
    Apple's background sets the two side by side."""
    companion = companion_colour(palette)
    if not companion:
        return
    for seg, x in positions.items():
        if seg in heights:
            continue
        reach = COMPANION_BACK if seg in upper else COMPANION_UNDER
        if abs(x - 0.5) <= reach:
            by_segment[seg] = {"hue": companion["hue"], "sat": companion["sat"], "v": by_segment[seg].get("v", 100)}


SHADE_FLAT = 15  # a run whose colours span less than this (degrees) is one colour: shaded instead
SHADE_LIGHT_SAT = 65  # the light end's saturation
SHADE_MIN_SPAN = 25  # the cover's own shades must span at least this to make a gradient


def shade_gradient(by_segment: dict, pixels: list, positions: dict, upper: set, heights: dict) -> None:
    """A one-colour cover (a sky blue) still makes a gradient: the cover's own shades of that
    colour, from its lightest to its deepest hue, across the run behind the monitor (lighter
    in the middle, deeper at the ends, symmetrical) and the other way round under the desk."""
    import math

    for run, middle_light in ((sorted((g for g in positions if g in upper and g not in heights), key=lambda g: positions[g]), True),
                              (sorted((g for g in positions if g not in upper and g not in heights), key=lambda g: positions[g]), False)):
        coloured = [g for g in run if by_segment[g]["sat"] > 0]
        if len(coloured) < len(run) * 0.7:
            continue
        hues = [by_segment[g]["hue"] for g in coloured]
        ref = hues[0]
        if max(min(abs(x - ref), 360 - abs(x - ref)) for x in hues) >= SHADE_FLAT:
            continue  # already more than one colour
        # The cover's own hues near that colour, by how much of it each covers.
        # (as signed offsets from it, so a red around 0 / 360 works too)
        near = sorted(((h - ref + 180) % 360) - 180 for _, _, h, s_, v in pixels
                      if s_ >= MAP_GREY and v >= MAP_DARK and min(abs(h - ref), 360 - abs(h - ref)) < 30)
        if len(near) < 20:
            continue
        lo, hi = ref + near[len(near) // 10], ref + near[len(near) * 9 // 10]
        if hi - lo < SHADE_MIN_SPAN:
            lo, hi = (lo + hi) / 2 - SHADE_MIN_SPAN / 2, (lo + hi) / 2 + SHADE_MIN_SPAN / 2
        if 180 <= ref <= 260 and lo < SHADE_BLUE_LIGHTEST:
            # A blue sky's pale end (cyan near the horizon) stays cyan, never green.
            lo = SHADE_BLUE_LIGHTEST
            hi = max(hi, lo + SHADE_MIN_SPAN)
        red = ref >= 345 or ref <= 10
        warm = not red and 10 < ref < SHADE_ORANGE_TO  # an orange (a gold or yellow keeps its way)
        if not red and 10 < ref < 60 and lo < SHADE_WARM_LOWEST:
            # An orange or amber's deep end stops short of red (the strip shows red from there):
            # a sepia cover is orange, not red.
            lo = SHADE_WARM_LOWEST
            hi = max(hi, lo + SHADE_MIN_SPAN)
        if red:
            # A red stays red (a paler red shows pink): its shades only from red to red-orange.
            lo, hi = 0, 14
        for g in coloured:
            edge = abs(positions[g] - 0.5) * 2  # 0 middle, 1 ends
            t = 0.5 - 0.5 * math.cos(math.pi * edge)  # smooth
            if not middle_light:
                t = 1 - t
            # Lighter = the lower hue for blues (towards cyan), as Apple's background lightens.
            # and paler (a light sky), the deep end fully saturated.
            sat = 100 if red else round(SHADE_LIGHT_SAT + (100 - SHADE_LIGHT_SAT) * t)
            # A warm colour lightens toward yellow (the higher hue), a blue toward cyan (lower).
            hue = hi - (hi - lo) * t if warm else lo + (hi - lo) * t
            by_segment[g] = {"hue": round(hue) % 360, "sat": sat, "v": 100}


SHADE_BLUE_LIGHTEST = 185  # a blue's light end stops at cyan (lower hues show green on the strip)
SHADE_WARM_LOWEST = 14     # an orange's deep end stops here (lower shows red on the strip)
SHADE_ORANGE_TO = 30       # an orange (below this) lightens toward amber, not toward red

LEG_SECOND_SHARE = 0.4  # a plain leg's top this much (of its height) takes the cover's second colour


LEG_FLARE = 0.22   # at the floor, a leg reads this much further into the cover than at the top
BACK_SHARE_MIN = 0.2  # a main colour with this share of the cover gets its share of the back run


MINOR_DEEP_SHARE = 0.12  # .. unless a deep (near-black) area of it covers this much
MINOR_SHARE = 0.04  # a hue on less of the cover than this (and not a palette colour) is not shown


def snap_minor(by_segment: dict, palette: list, pixels: list) -> None:
    """A segment showing a hue the cover barely has (a steel bar's blue tint, read where a leg's
    small window happened to land) takes the nearest of the cover's own colours instead."""
    colours = [c for c in palette if c["sat"] > 0]
    if not colours:
        return
    visible = [h for x, y, h, s_, v in pixels if s_ >= 0.25 and v >= MAP_DARK]
    deep = [h for x, y, h, s_, v in pixels if s_ >= DEEP_SAT and DEEP_V <= v < MAP_DARK]
    total = max(len(pixels), 1)
    keep = {}
    for seg, c in by_segment.items():
        if c["sat"] <= 0 or any(hue_apart(c["hue"], p["hue"]) < 40 for p in colours):
            continue
        key = round(c["hue"] / 10)
        if key not in keep:
            seen = sum(1 for h in visible if hue_apart(h, c["hue"]) <= 30) / total
            dark = sum(1 for h in deep if hue_apart(h, c["hue"]) <= 30) / total
            # Shown when the cover visibly has it, or as a big deep area (a navy sky); a black
            # background's faint cast is neither.
            keep[key] = seen >= MINOR_SHARE or dark >= MINOR_DEEP_SHARE
        if not keep[key]:
            near = min(colours, key=lambda p: hue_apart(c["hue"], p["hue"]))
            by_segment[seg] = {"hue": near["hue"], "sat": near["sat"], "v": 100}


def centre_back_patch(by_segment: dict, positions: dict, upper: set, landmarks: dict) -> None:
    """A patch behind the TV that sits about in its middle (a sun in the cover's centre) is made
    symmetrical around the TV's centre (the IR blaster): an odd number of segments, as many on
    each side."""
    centre = (landmarks or {}).get("irblaster")
    back = sorted((g for g in upper if g in by_segment), key=lambda g: positions[g])
    if centre not in back:
        return
    k = back.index(centre)

    def same(a, b):
        if (a["sat"] > 0) != (b["sat"] > 0):
            return False
        return a["sat"] == 0 or hue_apart(a["hue"], b["hue"]) < 25

    # The patch touching the centre: the run of one colour there (or just beside it).
    for start in (k, k - 1, k + 1):
        if not 0 <= start < len(back):
            continue
        lo = hi = start
        while lo > 0 and same(by_segment[back[lo - 1]], by_segment[back[start]]):
            lo -= 1
        while hi < len(back) - 1 and same(by_segment[back[hi + 1]], by_segment[back[start]]):
            hi += 1
        width = hi - lo + 1
        if width >= len(back) - 2 or lo == 0 or hi == len(back) - 1:
            continue  # the run's ground, not a patch
        if abs((lo + hi) / 2 - k) > 1.5 or (lo + hi) / 2 == k:
            return  # not about the centre, or centred already
        half = width // 2  # an even patch grows by one, to be odd
        colour = dict(by_segment[back[start]])
        left_out = dict(by_segment[back[lo - 1]])
        right_out = dict(by_segment[back[hi + 1]])
        for i in range(max(0, k - half - 2), min(len(back), k + half + 3)):
            if k - half <= i <= k + half:
                by_segment[back[i]] = dict(colour)
            elif lo <= i < k - half:
                by_segment[back[i]] = dict(left_out)
            elif k + half < i <= hi:
                by_segment[back[i]] = dict(right_out)
        return


def share_under(by_segment: dict, palette: list, pixels: list, positions: dict, upper: set, heights: dict) -> None:
    """Under the desk the cover's two main colours take about their shares too: the segments
    whose part of the cover (its lower part, at their place across) holds most of a colour short
    of its share take that colour, so it sits where it is on the cover."""
    under = [g for g in positions if g not in upper and g not in heights and g in by_segment]
    mains = sorted((c for c in palette if c["sat"] > 0 and not c.get("accent")), key=lambda c: -c["weight"])
    if len(under) < 4 or len(mains) < 2:
        return

    def near(h, k):
        return min(abs(h - k), 360 - abs(h - k)) < 25

    for col in mains[:2]:
        want = round(col["weight"] * len(under))
        have = [g for g in under if by_segment[g]["sat"] > 0 and near(by_segment[g]["hue"], col["hue"])]
        if len(have) >= want or col["weight"] < BACK_SHARE_MIN:
            continue
        # How much of this colour the cover holds at each place (its lower part, a narrow column).
        score = {}
        for g in under:
            x = positions[g]
            hit = total = 0
            for px, py, h, s_, v in pixels:
                if py >= 0.35 and abs(px - x) <= 0.1:
                    total += 1
                    if s_ >= 0.25 and v >= 0.1 and near(h, col["hue"]):
                        hit += 1
            score[g] = hit / total if total else 0
        src = dict(by_segment[have[0]]) if have else {"hue": col["hue"], "sat": col["sat"], "v": 100}
        for g in sorted((g for g in under if g not in have), key=lambda g: -score[g])[:want - len(have)]:
            if score[g] > 0.3:
                by_segment[g] = dict(src)


def share_back(by_segment: dict, palette: list, positions: dict, upper: set, landmarks: dict = None) -> None:
    """Behind the monitor each main colour takes about its share of the cover (as the Apple TV's
    own background spreads it): a colour short of its share grows outwards from where it is (or
    from its place across the cover), over the run's commonest colour."""
    back = sorted((g for g in upper if g in by_segment), key=lambda g: positions[g])
    if len(back) < 4:
        return

    def same(c, h):
        return c["sat"] > 0 and min(abs(c["hue"] - h), 360 - abs(c["hue"] - h)) < 25

    mains = sorted((c for c in palette if c["sat"] > 0 and not c.get("accent")), key=lambda c: -c["weight"])
    if len(mains) < 2:
        return
    ground = mains[0]  # the cover's biggest colour: the one the others grow over
    for col in mains[1:]:
        if col["weight"] < BACK_SHARE_MIN:
            continue
        want = min(len(back) - 2, round(col["weight"] * len(back)))
        have = [i for i, g in enumerate(back) if same(by_segment[g], col["hue"])]
        if len(have) >= want:
            continue
        src = dict(by_segment[back[have[len(have) // 2]]]) if have else {"hue": col["hue"], "sat": col["sat"], "v": 100}
        span = centred_span(back, have, col, want, positions, landmarks or {})
        if span:
            # Centred on the cover: a symmetrical patch behind the TV (between its stands, or
            # out to the Stream Deck and the phone stand for a bigger share).
            for g in span:
                if same(by_segment[g], ground["hue"]) or same(by_segment[g], col["hue"]):
                    by_segment[g] = dict(src)
            continue
        if have:
            lo, hi = min(have), max(have)
            middle = (positions[back[lo]] + positions[back[hi]]) / 2
        else:
            lo = hi = min(range(len(back)), key=lambda i: abs(positions[back[i]] - col["x"]))
            src = {"hue": col["hue"], "sat": col["sat"], "v": 100}
            middle = positions[back[lo]]
        # Between its ends, the ground colour takes this colour too.
        for i in range(lo, hi + 1):
            if same(by_segment[back[i]], ground["hue"]):
                by_segment[back[i]] = dict(src)
        count = hi - lo + 1
        while count < want and (lo > 0 or hi < len(back) - 1):
            centre = (positions[back[lo]] + positions[back[hi]]) / 2
            left = lo > 0 and (hi == len(back) - 1 or centre >= middle)
            j = lo - 1 if left else hi + 1
            if not same(by_segment[back[j]], ground["hue"]):
                break  # another colour's place: stop there
            by_segment[back[j]] = dict(src)
            lo, hi = (j, hi) if left else (lo, j)
            count += 1


CENTRED_REACH = 0.15  # a colour whose patch is centred within this of the middle is shown symmetrical


def centred_span(back: list, have: list, col: dict, want: int, positions: dict, landmarks: dict):
    """The saved symmetrical span behind the TV for a colour centred on the cover: between the
    TV stands, or (for a share bigger than that) from the Stream Deck to the phone stand."""
    stands = (landmarks.get("_spans") or {}).get("tvstands")
    if not stands or len(stands) != 2:
        return None
    middle = (positions[back[min(have)]] + positions[back[max(have)]]) / 2 if have else col["x"]
    if abs(middle - 0.5) > CENTRED_REACH:
        return None
    lo, hi = sorted(stands)
    if want > hi - lo + 1 and landmarks.get("streamdeck") is not None and landmarks.get("phonestand") is not None:
        lo, hi = sorted((landmarks["streamdeck"], landmarks["phonestand"]))
    return [g for g in back if lo <= g <= hi]


def widen_leg_spots(by_segment: dict, heights: dict) -> None:
    """A colour that lands on a single segment of a leg (a small patch on the cover's edge) is
    hard to see on the wall: it takes a neighbouring segment too, so it shows as a patch."""
    segs = sorted(heights)
    runs, run = [], []
    for g in segs:
        # A run ends where the strip jumps, or turns (down a leg, then back up it).
        turns = len(run) >= 2 and (heights[g] - heights[run[-1]]) * (heights[run[-1]] - heights[run[-2]]) <= 0
        if run and (g != run[-1] + 1 or turns):
            runs.append(run)
            run = []
        run.append(g)
    if run:
        runs.append(run)

    def far(a, b):
        if (a["sat"] == 0) != (b["sat"] == 0):
            return True
        return a["sat"] > 0 and min(abs(a["hue"] - b["hue"]), 360 - abs(a["hue"] - b["hue"])) >= 30

    for run in runs:
        run = sorted(run, key=lambda g: heights[g])  # top to floor
        src = {g: dict(by_segment[g]) for g in run}
        for i, g in enumerate(run):
            prev = src[run[i - 1]] if i > 0 else None
            nxt = src[run[i + 1]] if i + 1 < len(run) else None
            if prev is None or nxt is None or not (far(src[g], prev) and far(src[g], nxt)):
                continue  # (an end segment, or part of a patch already)
            # Into the neighbour that is not itself part of a patch of its own.
            j = i + 1
            after = src[run[i + 2]] if i + 2 < len(run) else None
            if after is not None and not far(nxt, after):
                j = i - 1
            by_segment[run[j]] = dict(src[g])


def vary_legs(by_segment: dict, palette: list, positions: dict, heights: dict) -> None:
    """A leg that came out all the cover's main colour (its edge plain, as a black sky) is no
    layer of its own: its top takes the cover's second main colour, the floor end keeps the main
    one, so the legs frame the desk in the cover's two colours."""
    main = [c for c in sorted(palette, key=lambda c: -c["weight"]) if c["sat"] > 0 and not c.get("accent")]
    if len(main) < 2 or main[1]["weight"] < 0.12:
        return

    def near(a, b):
        return min(abs(a - b), 360 - abs(a - b)) < 30

    for left in (True, False):
        leg = [g for g in heights if (positions[g] < 0.5) == left]
        coloured = [g for g in leg if by_segment[g]["sat"] > 0]
        if not leg or len(coloured) < len(leg) or not all(near(by_segment[g]["hue"], main[0]["hue"]) for g in leg):
            continue
        for g in leg:
            if heights[g] <= LEG_SECOND_SHARE:
                by_segment[g] = {"hue": main[1]["hue"], "sat": main[1]["sat"], "v": 100}


def blend_back(by_segment: dict, positions: dict, upper: set, heights: dict) -> None:
    """The run behind the monitor as a gradient: each segment mixed with its neighbours (by colour
    on the colour wheel), so the cover's colours flow into each other instead of sitting in
    blocks. White and grey take no part (a colour never fades to white)."""
    import math

    back = sorted((seg for seg in positions if seg in upper and seg not in heights), key=lambda seg: positions[seg])
    src = {seg: dict(by_segment[seg]) for seg in back}
    for i, seg in enumerate(back):
        if src[seg]["sat"] == 0:
            continue
        xs = ys = w = sat = deep = 0.0
        for j in range(max(0, i - BACK_BLEND), min(len(back), i + BACK_BLEND + 1)):
            c = src[back[j]]
            if c["sat"] == 0 or min(abs(c["hue"] - src[seg]["hue"]), 360 - abs(c["hue"] - src[seg]["hue"])) > BLEND_REACH:
                continue  # only neighbouring colours blend (blue and yellow would make a green not on the cover)
            k = (BACK_BLEND + 1 - abs(i - j)) * c["sat"] / 100
            xs += math.cos(math.radians(c["hue"])) * k
            ys += math.sin(math.radians(c["hue"])) * k
            sat += c["sat"] * k
            deep += c.get("deep", 0) * k
            w += k
        if w and math.hypot(xs, ys) / w > 0.35:
            # (Two opposite colours side by side, blue and yellow, would mix to grey: kept as they are.)
            by_segment[seg] = {"hue": round(math.degrees(math.atan2(ys, xs)) % 360), "sat": round(sat / w), "v": 100}
            if deep:
                by_segment[seg]["deep"] = round(deep / w, 2)  # (a navy stays a deeper blue)


def ensure_colours(by_segment: dict, palette: list, positions: dict, upper: set, heights: dict,
                   pixels: list = None, landmarks: dict = None, spans: dict = None) -> None:
    """Every colour of the cover's palette shows behind the monitor, as Apple's background shows
    each of a cover's colours as a glow of its own: one the cover map left out (thin lines, a
    small area) gets a patch of segments where it sits across the cover, its size by its share."""
    back = sorted((seg for seg in positions if seg in upper and seg not in heights), key=lambda seg: positions[seg])
    if not back:
        return
    taken = set()

    def shown(c):
        return any(by_segment[seg]["sat"] > 0 and min(abs(by_segment[seg]["hue"] - c["hue"]), 360 - abs(by_segment[seg]["hue"] - c["hue"])) < 30
                   for seg in back)

    # Only segments showing the run's commonest colour (or white) give way: a colour the map
    # already placed (the yellow of a cover's corner) is never painted over.
    hues = [round(by_segment[seg]["hue"] / 30) % 12 for seg in back if by_segment[seg]["sat"] > 0]
    common = max(set(hues), key=hues.count) if hues else None

    def free(seg):
        c = by_segment[seg]
        return seg not in taken and (c["sat"] == 0 or round(c["hue"] / 30) % 12 == common)

    for c in sorted((c for c in palette if c["sat"] > 0), key=lambda c: -c["weight"]):
        if shown(c):
            continue
        # An odd number of segments, centred on the one nearest where the colour sits (a colour
        # in the cover's middle is centred on the IR blaster, not off to one side).
        width = max(1, min(5, round(c["weight"] * len(back))))
        width += 1 - width % 2
        # Where the colour sits across the whole cover (its pixels' middle; the hotspot is only
        # its densest part): one about the middle is centred on the IR blaster, a big one
        # between the TV's stands.
        where = colour_middle(pixels, c) if pixels else None
        x = c["x"] if where is None else where
        centre = (landmarks or {}).get("irblaster")
        stands = (spans or {}).get("tvstands")
        if where is not None and abs(where - 0.5) <= CENTRED_REACH and centre in back:
            if stands and width >= 5:
                lo, hi = sorted(stands)
                near = [g for g in back if lo <= g <= hi and free(g)]
            else:
                k = back.index(centre)
                near = [back[i] for i in range(k - width // 2, k + width // 2 + 1) if 0 <= i < len(back) and free(back[i])]
            for seg in near:
                by_segment[seg] = {"hue": c["hue"], "sat": max(c["sat"], 85), "v": 100}
                taken.add(seg)
            continue
        middle = min(range(len(back)), key=lambda i: abs(positions[back[i]] - x))
        near = [back[i] for i in range(middle - width // 2, middle + width // 2 + 1)
                if 0 <= i < len(back) and free(back[i])]
        for seg in near:
            by_segment[seg] = {"hue": c["hue"], "sat": max(c["sat"], 85), "v": 100}
            taken.add(seg)


def colour_middle(pixels: list, colour: dict):
    """The middle (0-1 across) of a cover colour's pixels, or None when it has too few."""
    xs = [x for x, y, h, s_, v in pixels if s_ >= 0.3 and v >= 0.15 and hue_apart(h, colour["hue"]) < 25]
    if len(xs) < 12:
        return None
    # (A colour split between the two edges, as trees either side, is not in the middle.)
    if sum(1 for x in xs if 0.35 <= x <= 0.65) < 0.3 * len(xs):
        return None
    return sum(xs) / len(xs)


DEEP_NEAR = 80          # a near-black tint counts only this close in hue to a visible colour ..
DEEP_NEAR_SHARE = 0.01  # .. one on at least this much of the cover
DEEP_CAST_HUES = (270, 355)  # a near-black tint in these hues (magenta, pink) is a black JPEG's cast ..
DEEP_NEAR_MAGENTA = 30       # .. and counts only this close to a visible colour


QUAD_SIZE = 0.4     # each corner of the cover read this far in (of its width and height)
QUAD_APART = 35     # four corners this far apart in hue (each pair) make the four-quarter look


FIGURE_MIN_SAT = 0.35  # a figure's pixels at least this vivid


def figure_row(pixels: list):
    """For a cover that is mostly plain (white, grey or black) with three or more coloured
    shapes across it: x -> the colour of the nearest shape, so each keeps its own place and hue."""
    import math

    coloured = [(x, h) for x, y, h, s_, v in pixels if s_ >= FIGURE_MIN_SAT and v >= 0.15]
    if not pixels or len(coloured) > 0.4 * len(pixels) or len(coloured) < 12:
        return None
    # The rest plain: white / light grey or black, not a photo's soft tones.
    plain = sum(1 for x, y, h, s_, v in pixels if s_ < 0.15 and (v > 0.75 or v < 0.12))
    if plain < 0.55 * len(pixels):
        return None
    bins = {}
    for x, h in coloured:
        bins.setdefault(min(19, int(x * 20)), []).append(h)
    groups = []
    for b, hues in sorted(bins.items()):
        if len(hues) < 3:
            continue
        cx = sum(math.cos(math.radians(h)) for h in hues)
        cy = sum(math.sin(math.radians(h)) for h in hues)
        groups.append(((b + 0.5) / 20, round(math.degrees(math.atan2(cy, cx))) % 360))
    if not groups or groups[-1][0] - groups[0][0] < 0.5:
        return None
    # Separate shapes, with plain gaps between them (not one framed picture).
    first, last = min(bins), max(bins)
    if sum(1 for b in range(first, last + 1) if len(bins.get(b, [])) < 3) < 2:
        return None
    # Distinct shapes: neighbouring bins of one hue are one shape.
    distinct = [groups[0][1]]
    for _, h in groups[1:]:
        if min(abs(h - distinct[-1]), 360 - abs(h - distinct[-1])) >= 20:
            distinct.append(h)
    if len(distinct) < 3:
        return None

    def colour(x: float) -> dict:
        _, h = min(groups, key=lambda g: abs(g[0] - x))
        return {"hue": h, "sat": 100, "v": 100}

    return colour


def quadrant_colours(pixels: list, palette: list):
    """The cover's four corners, when each is its own distinct colour: {(top, left): colour}."""
    quads = {}
    for top in (True, False):
        for left in (True, False):
            x0, x1 = (0.0, QUAD_SIZE) if left else (1.0 - QUAD_SIZE, 1.0001)
            y0, y1 = (0.0, QUAD_SIZE) if top else (1.0 - QUAD_SIZE, 1.0001)
            c = map_colour(pixels, palette, x0, x1, y0, y1)
            if c.get("empty") or c["sat"] <= 0:
                return None
            quads[(top, left)] = {"hue": c["hue"], "sat": c["sat"], "v": 100}
    hues = [c["hue"] for c in quads.values()]
    for i in range(4):
        for j in range(i + 1, 4):
            d = abs(hues[i] - hues[j])
            if min(d, 360 - d) < QUAD_APART:
                return None
    return quads


LEG_MIN_V = 0.3     # a leg's part of the cover lit at least this bright (its coloured pixels) has a colour
LEG_MIN_SHARE = 0.1  # .. on this share of the window
LEG_MIN_CHROMA = 0.15  # .. or this deeply coloured (a dark navy, not a dim grey-blue shadow)


def leg_lit(pixels: list, x0: float, x1: float, y0: float, y1: float) -> bool:
    """Whether this part of the cover's edge has colour or light of its own (not black, not only
    a dim shadow)."""
    part = [p for p in pixels if x0 <= p[0] < x1 and y0 <= p[1] < y1]
    return bool(part) and sum(1 for p in part if p[4] >= LEG_MIN_V or p[3] * p[4] >= LEG_MIN_CHROMA) >= LEG_MIN_SHARE * len(part)


def map_states(palette: list, field: dict, positions: dict, heights: dict, upper: set, landmarks: dict,
               angle: float = 0.0, total: int = STRIP_SEGMENTS, spans: dict = None):
    """The desk as the cover enlarged, left to right as on the cover and top to bottom: the run
    behind the monitor reads its upper half, the run under the desk its lower middle, each leg its
    edge from the top down. Accents are spots at the saved places; a slow sway moves it all."""
    import math

    pixels = (field or {}).get("pixels")
    if not palette or not pixels or not positions:
        return [], []
    # Near-black pixels count as a colour (a deep navy) only beside a colour the cover visibly
    # has: a black background's faint cast (magenta in a black JPEG) is black, not a new colour.
    seen = {}
    for x, y, h, s_, v in pixels:
        if v >= MAP_DARK and s_ >= 0.25:
            seen.setdefault(int(h // 30) % 12, []).append(h)
    # The visible colours' own hues (not their bin's middle: an orange at 23 is not "15").
    shown = [
        math.degrees(math.atan2(sum(math.sin(math.radians(h)) for h in hs),
                                sum(math.cos(math.radians(h)) for h in hs))) % 360
        for hs in seen.values() if len(hs) >= DEEP_NEAR_SHARE * len(pixels)
    ]

    def deep_kept(h):
        # A magenta / pink tint in the black is the usual JPEG cast of a black background: it
        # counts only beside a visible colour right next to it (a dark plum by a pink), never
        # beside an orange or red (Rock or Bust's black read as magenta across the desk).
        reach = DEEP_NEAR_MAGENTA if DEEP_CAST_HUES[0] <= h <= DEEP_CAST_HUES[1] else DEEP_NEAR
        return any(hue_apart(h, k) <= reach for k in shown)

    pixels = [
        (x, y, h, 0.0, v) if v < MAP_DARK and s_ >= DEEP_SAT and not deep_kept(h)
        else (x, y, h, s_, v)
        for x, y, h, s_, v in pixels
    ]
    # Where each colour goes across the desk: decided from the whole cover. A colour whose pixels
    # sit about its middle (a pool across the cover's centre) goes in the middle, wherever its
    # densest part is; one off to a side keeps its place there.
    placed = []
    for c in palette:
        if c["sat"] > 0:
            where = colour_middle(pixels, c)
            if where is not None and abs(where - 0.5) <= CENTRED_REACH:
                c = {**c, "x": 0.5}
        placed.append(c)
    palette = placed
    cast = next((c for c in palette if c.get("cast")), None)
    if cast:
        # The cover's muted tint is its colour: its pixels read as that colour, not grey.
        def tinted(h):
            return min(abs(h - cast["hue"]), 360 - abs(h - cast["hue"])) < 40

        pixels = [
            (x, y, h, 0.6, max(v, 0.3)) if CAST_MIN_S <= s_ < 0.25 and v >= 0.12 and tinted(h) else (x, y, h, s_, v)
            for x, y, h, s_, v in pixels
        ]
    sway = (angle / BLOB_SWIRL if BLOB_SWIRL else 0.0) * MAP_SWAY
    by_segment = {}
    leg_dark = []
    # The run under the desk is seen only as a wash of light: one colour, the cover's biggest.
    # The cover's detail goes where it is seen: the run behind the monitor (left to right) and the
    # legs, lighting the wall at the desk's sides (each its edge of the cover, top to bottom).
    wash = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
    if wash.get("empty"):
        wash = {"hue": 0, "sat": 0, "v": wash.get("v", 100)}
    else:
        wash = {"hue": wash["hue"], "sat": max(wash["sat"], 70), "v": 100}
    main = max((c for c in palette if c["sat"] > 0), key=lambda c: c["weight"], default=None)
    main_hue = main["hue"] if main else None
    for seg, x in positions.items():
        cx = min(max(x + sway, 0.0), 1.0)
        if seg not in upper and seg not in heights:
            # Under the desk: a soft gradient of the cover's lower part, left to right (wide
            # windows, so neighbouring colours blend); table front adds the biggest colour over it.
            c = map_colour(pixels, palette, cx - UNDER_WINDOW, cx + UNDER_WINDOW, 0.35, 1.0001)
            by_segment[seg] = c
            continue
        if seg in heights:
            y = 0.15 + 0.85 * heights[seg]
            # The cover's very edge (a stripe down its side shows on that leg).
            # Lower down, the leg reads further in (as the cover's bottom spreads to the floor).
            reach = LEG_EDGE + LEG_FLARE * heights[seg]
            ex = (0.0, LEG_EDGE) if x < 0.5 else (1.0 - LEG_EDGE, 1.0001)
            edge = map_colour(pixels, palette, *ex, y - 0.12, y + 0.12)
            if not leg_lit(pixels, *ex, y - 0.12, y + 0.12):
                edge = {"empty": True}
            if not edge.get("empty") and edge["sat"] > 0 and main_hue is not None and hue_apart(edge["hue"], main_hue) >= 40:
                # A stripe of its own down the cover's side (not its main colour): the leg is it.
                by_segment[seg] = edge
                continue
            x0, x1 = (0.0, reach) if x < 0.5 else (1.0 - reach, 1.0001)
            # The leg is its edge of the cover (left edge, left leg), top to bottom.
            x0, x1 = ex
            c = map_colour(pixels, palette, x0, x1, y - 0.12, y + 0.12)
            if not leg_lit(pixels, x0, x1, y - 0.12, y + 0.12):
                # The edge black or only dim shadow there: no colour of its own (the leg carries
                # its colour from further along, below).
                c = {"empty": True}
            elif c.get("empty"):
                # A white or grey edge (a white sleeve): the leg white there.
                part = [p for p in pixels if x0 <= p[0] < x1 and y - 0.12 <= p[1] < y + 0.12]
                if part and sum(1 for p in part if p[4] >= 0.6 and p[3] < MAP_GREY) >= 0.5 * len(part):
                    c = {"hue": 0, "sat": 0, "v": 100}
            if c.get("empty"):
                leg_dark.append(seg)
                continue
        elif seg in upper:
            # The cover's upper part at that place across it (where its picture mostly is).
            c = map_colour(pixels, palette, cx - MAP_WINDOW, cx + MAP_WINDOW, 0.0, BACK_DEPTH)
        else:
            c = map_colour(pixels, palette, cx - MAP_WINDOW, cx + MAP_WINDOW, 0.4, 0.9)
            # A slow wave of brightness along the run under the desk.
            if ALBUM_MOTION:
                wave = 0.5 + 0.5 * math.cos(2 * math.pi * (x - sway * 4) / UNDER_WAVE_LENGTH)
                c["v"] = round(c.get("v", 100) * (1 - UNDER_WAVE_DEPTH * wave))
        by_segment[seg] = c
    # Legs: where its edge has no colour, a leg carries the colour of the nearest part of the same
    # leg that has one; a leg whose whole edge is black reads inwards at each height instead.
    for left in (True, False):
        leg = [g for g in heights if (positions[g] < 0.5) == left]
        dark = [g for g in leg if g in leg_dark]
        shown = [g for g in leg if g not in leg_dark and g in by_segment]
        for g in dark:
            if shown:
                near = min(shown, key=lambda o: (abs(heights[o] - heights[g]), o))
                by_segment[g] = dict(by_segment[near])
                continue
            # A whole edge black: the leg the colour of the run it meets at the desk's top
            # (the end of the run behind the monitor on its side), no new colour.
            back = [o for o in positions if o in upper and o not in heights and o in by_segment]
            if back:
                end = min(back, key=lambda o: positions[o]) if left else max(back, key=lambda o: positions[o])
                by_segment[g] = dict(by_segment[end])
    quads = quadrant_colours(pixels, palette)
    row = None if quads else figure_row(pixels)
    if row:
        # A plain (white / black) cover with figures across it in their own colours: the whole
        # desk is that row, left to right (each leg its side's figure).
        for seg, x in positions.items():
            if seg in heights:
                x = 0.0 if x < 0.5 else 1.0
            by_segment[seg] = row(x)
    elif quads:
        # Four distinct corners: the desk in four quarters, as the cover's (the run behind the
        # monitor its top half, the run under the desk its bottom half, each leg its side's top
        # corner above and bottom corner below), split at the desk's middle.
        centre = (landmarks or {}).get("irblaster")
        for seg, x in positions.items():
            left = x < 0.5
            if seg in heights:
                top = heights[seg] < 0.5
            else:
                top = seg in upper
            by_segment[seg] = dict(quads[(top, left)])
        if centre in by_segment and centre in upper:
            # Behind the TV the split is at its centre (the IR blaster): that segment shades
            # between the two top corners, so neither side reaches past the middle.
            import math as _m
            a, b = quads[(True, True)], quads[(True, False)]
            hx = _m.cos(_m.radians(a["hue"])) + _m.cos(_m.radians(b["hue"]))
            hy = _m.sin(_m.radians(a["hue"])) + _m.sin(_m.radians(b["hue"]))
            by_segment[centre] = {"hue": round(_m.degrees(_m.atan2(hy, hx))) % 360, "sat": 100, "v": 100}
        LOG.debug("Table light: four corners %s", {k: v["hue"] for k, v in quads.items()})
    else:
        fill_empty(by_segment, palette, pixels)
        ensure_colours(by_segment, palette, positions, upper, heights, pixels, landmarks, spans)
        companion_share(by_segment, palette, positions, upper, heights)
        share_back(by_segment, palette, positions, upper, {**(landmarks or {}), "_spans": spans or {}})
        share_under(by_segment, palette, pixels, positions, upper, heights)
        if cast:
            # A tinted cover shows only its palette (not the faces' soft orange at its edges).
            for seg, c in by_segment.items():
                if c["sat"] > 0 and all(p["sat"] <= 0 or min(abs(c["hue"] - p["hue"]), 360 - abs(c["hue"] - p["hue"])) >= 40 for p in palette):
                    near = min((p for p in palette if p["sat"] > 0), key=lambda p: min(abs(c["hue"] - p["hue"]), 360 - abs(c["hue"] - p["hue"])))
                    by_segment[seg] = {"hue": near["hue"], "sat": near["sat"], "v": 100}
        blend_back(by_segment, positions, upper, heights)
        # (Legs are their edges of the cover: no second colour added to a plain leg.)
        widen_leg_spots(by_segment, heights)
        shade_gradient(by_segment, pixels, positions, upper, heights)
        centre_back_patch(by_segment, positions, upper, landmarks)
        highlights = [c for c in palette if c.get("accent") and c["sat"] > 0]
        for seg, c in accent_map(highlights, pixels, positions, upper, landmarks, palette).items():
            by_segment[seg] = c
    snap_minor(by_segment, palette, pixels)
    level = cover_level(palette)
    states = [
        # Every segment at full brightness: the strip renders colours true only at 100%.
        [strip_translate(deep_blue(c)), c["sat"], STRIP_LEVEL, 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]
    shown = [{"place": name, "hue": states[seg][0], "sat": states[seg][1]} for name, seg in sorted((landmarks or {}).items(), key=lambda kv: positions.get(kv[1], 0)) if seg < total]
    return states, shown


MAP_SWAY = 0.015
BACK_DEPTH = 0.6  # the run behind the monitor reads the cover from its top down to this
UNDER_WINDOW = 0.25  # under the desk each segment reads this far either side (a soft gradient)  # how far the cover drifts side to side under the desk's places (of its width)


def cover_field(data: bytes) -> dict:
    """The cover as two rows of colours ("top" and "bottom" halves), FIELD_BANDS columns each,
    left to right; columns without colour take their neighbour's."""
    pixels = _cover_pixels_xy(data)
    field = {}
    for half, (y0, y1) in (("top", (0.0, 0.5)), ("bottom", (0.5, 1.0))):
        bands = []
        for i in range(FIELD_BANDS):
            x0, x1 = i / FIELD_BANDS, (i + 1) / FIELD_BANDS
            bands.append(_band_colour([(r, g, b) for x, y, r, g, b in pixels if x0 <= x < x1 and y0 <= y < y1]))
        field[half] = bands
    # Gaps: the nearest coloured column (the other half's when a half has none).
    for half, other in (("top", "bottom"), ("bottom", "top")):
        bands = field[half]
        known = [i for i, c in enumerate(bands) if c]
        if not known:
            field[half] = list(field[other])
            continue
        field[half] = [c or bands[min(known, key=lambda k: abs(k - i))] for i, c in enumerate(bands)]
    # The left and right edges, top to bottom (for the legs).
    for side, (x0, x1) in (("left", (0.0, 0.2)), ("right", (0.8, 1.0))):
        rows = []
        for i in range(EDGE_ROWS):
            y0, y1 = i / EDGE_ROWS, (i + 1) / EDGE_ROWS
            rows.append(_band_colour([(r, g, b) for x, y, r, g, b in pixels if x0 <= x < x1 and y0 <= y < y1]))
        known = [i for i, c in enumerate(rows) if c]
        field[side] = [c or rows[min(known, key=lambda k: abs(k - i))] for i, c in enumerate(rows)] if known else None
    if not any(field["top"]) and not any(field["bottom"]):
        field = {"top": [{"hue": 0, "sat": 0}] * FIELD_BANDS, "bottom": [{"hue": 0, "sat": 0}] * FIELD_BANDS}
    return field


BLOB_SIZE = 0.3  # how far a colour's glow reaches from its place (of the desk / cover)
BLOB_SWIRL = 0.5  # radians the colours turn around the centre at most (the slow movement)


def _rgb_of(c):
    import colorsys

    r, g, b = colorsys.hsv_to_rgb((c["hue"] % 360) / 360, c["sat"] / 100, 1.0)
    return r, g, b


def blob_colour(palette: list, x: float, y: float, angle: float = 0.0) -> dict:
    """The colour at a place on the desk (x 0 left - 1 right, y 0 top - 1 floor) when the cover's
    colours sit there as large soft glows, each at its place on the cover (turned by angle around
    the centre): mostly the nearest colour, blended smoothly where two meet."""
    import colorsys
    import math

    if not palette:
        return {"hue": 0, "sat": 0}
    if palette and all(c.get("anchor") is not None for c in palette):
        # Colours pinned to the desk's places: they stay there, their borders breathing a little
        # side to side (neighbouring places move opposite ways).
        sway = angle / BLOB_SWIRL if BLOB_SWIRL else 0.0
        weights, total = [], 0.0
        for c in palette:
            cx = c["x"] + ANCHOR_SWAY * sway * (1 if c["anchor"] % 2 else -1)
            d2 = (x - cx) ** 2 + ((y - c["y"]) * ANCHOR_HEIGHT) ** 2
            w = math.exp(-d2 / (2 * BLOB_SIZE * BLOB_SIZE)) ** 4
            weights.append(w)
            total += w
        return _two_colours(palette, weights, total)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    # The colours' places spread out to fill the desk (their directions from the centre kept):
    # covers often have their colours near the middle, which would blend them all together.
    offsets = [(c["x"] - 0.5, c.get("y", 0.5) - 0.5) for c in palette]
    if len(palette) > 1:
        # Colours on top of each other: put apart around the centre, biggest first.
        for i, (ox, oy) in enumerate(offsets):
            if math.hypot(ox, oy) < 0.03:
                turn = 2 * math.pi * i / len(palette)
                offsets[i] = (0.1 * math.cos(turn), 0.1 * math.sin(turn))
        far = max(math.hypot(ox, oy) for ox, oy in offsets) or 1
        offsets = [(ox * 0.42 / far, oy * 0.42 / far) for ox, oy in offsets]
    weights, total = [], 0.0
    for c, (cx, cy) in zip(palette, offsets):
        cx, cy = 0.5 + cx * cos_a - cy * sin_a, 0.5 + cx * sin_a + cy * cos_a
        d2 = (x - cx) ** 2 + (y - cy) ** 2
        # Bigger colours glow wider; the square makes the nearest colour clearly win.
        reach = BLOB_SIZE * (0.7 + 0.6 * math.sqrt(c["weight"]))
        w = (max(c["weight"], 0.1) * math.exp(-d2 / (2 * reach * reach))) ** 4
        weights.append(w)
        total += w
    return _two_colours(palette, weights, total)


def _two_colours(palette: list, weights: list, total: float) -> dict:
    """The colour where the two strongest glows meet: close hues blend, contrasting ones each keep
    their own colour and dim toward the border."""
    order = sorted(range(len(palette)), key=lambda i: -weights[i])
    i = order[0]
    first = palette[i]
    if total <= 0 or len(order) == 1:
        return {"hue": first["hue"], "sat": first["sat"], "v": 100}
    j = order[1]
    second = palette[j]
    wi, wj = weights[i], weights[j]
    share = wj / (wi + wj)  # 0: deep in the first colour, 0.5: on the border
    hue_gap = min(abs(first["hue"] - second["hue"]), 360 - abs(first["hue"] - second["hue"]))
    close = hue_gap < 70 or first["sat"] == 0 or second["sat"] == 0
    if close:
        # Neighbouring hues (or white): a smooth blend, full brightness.
        if first["sat"] == 0 or second["sat"] == 0:
            c = {"hue": (first if first["sat"] else second)["hue"],
                 "sat": round(first["sat"] + (second["sat"] - first["sat"]) * share)}
        else:
            c = _mix(first, second, share)
        c["v"] = 100
        return c
    # Contrasting hues never mix (orange and blue would make magenta): each keeps its own colour
    # and dims toward the border, as Apple's backgrounds go dark between their colours.
    return {"hue": first["hue"], "sat": first["sat"], "v": round(15 + 85 * (1 - 2 * share) ** 0.7)}


ANCHOR_SWAY = 0.05  # how far the borders between pinned colours move side to side (of the desk)
ANCHOR_HEIGHT = 0.6  # height counts less than width when finding a segment's nearest place


def desk_anchors(landmarks: dict, positions: dict, heights: dict, upper: set) -> list:
    """The desk's places colours are pinned to: the saved landmarks (Stream Deck, IR blaster, phone
    stand, charger ..) where they are on the desk, and the foot of each leg."""
    places = []
    for name, seg in sorted((landmarks or {}).items(), key=lambda kv: positions.get(kv[1], 0.5)):
        if seg not in positions:
            continue
        y = (0.3 + 0.7 * heights[seg]) if seg in heights else 0.2 if seg in upper else 0.6
        places.append((name, positions[seg], y))
    if places:
        # And the ends of the run under the desk, so its far ends have colours of their own.
        places += [("left leg", 0.0, 1.0), ("right leg", 1.0, 1.0), ("under left", 0.1, 0.6), ("under right", 0.9, 0.6)]
    return places


def anchor_palette(palette: list, places: list) -> list:
    """The cover's colours pinned to the desk's places: biggest colour first, each to the free place
    nearest where it is on the cover; places left over take the nearest colour, so every place,
    and so every segment, has a colour, and the borders between colours fall between the places."""
    import math

    if not palette or not places:
        return []
    colours = sorted(palette, key=lambda c: -c["weight"])[: len(places)]
    dist = lambda c, p: math.hypot(c["x"] - p[1], (c.get("y", 0.5) - p[2]) * ANCHOR_HEIGHT)
    owner, free = {}, list(range(len(places)))
    for c in colours:
        i = min(free, key=lambda k: dist(c, places[k]))
        owner[i] = c
        free.remove(i)
    for i in free:
        owner[i] = min(colours, key=lambda c: dist(c, places[i]) / (0.6 + c["weight"]))
    return [dict(owner[i], x=places[i][1], y=places[i][2], anchor=i, place=places[i][0]) for i in sorted(owner)]


UNDER_BASE = 0.2  # how strongly the dominant colour holds the run under the desk against the pools
UNDER_POOL = 0.13  # a pool's half-width under the desk (of the desk's width)
UNDER_WAVE_LENGTH = 0.5  # the brightness wave under the desk: one bright and one dim stretch this long
UNDER_WAVE_DEPTH = 0.15  # how dim its dim stretches get
UNDER_WAVE_TRAVEL = 0.5  # how far it travels either way as the look sways


EXTRA_LEVEL = 1.0  # the other lights (table front, Footwell): this share of full brightness unless set


FLOOR_DARK = 35  # the floor light goes off when the cover's bottom is darker than this (0-100)
ALBUM_STRIP_BRIGHTNESS = 100  # the Table strip's own brightness during the glow: full (segments dim only for effects)


NEUTRAL_ACCENT_SHARE = 0.1  # accents under this share of a colourless cover stay highlights
STRIP_LEVEL = 100  # the strip's segments always at full brightness (colours render true only there)
NEUTRAL_LEVEL = 1.0  # white and grey glow at this share (a grey cover is a soft background)


LED_HUES = [(100, 100), (132, 120), (175, 160), (190, 196), (205, 213), (230, 236), (250, 250)]


STRIP_YELLOWS = [(25, 27), (43, 53), (55, 60), (70, 72)]  # the table strip (L930) shows yellows orange


# The translator: how the Table strip (L930) really shows each hue it is sent, measured from
# photos of calibration patterns beside the same colours on the TV (2026-12-07), corrected by
# eye where the camera disagreed (lime sent shows yellow; blue-violets show pink).
# (hue sent, hue seen), rising.
STRIP_SEEN = [(0, 0), (15, 16), (30, 24), (53, 43), (75, 52), (90, 56), (105, 70), (120, 125),
              (135, 165), (150, 177), (165, 182), (180, 195), (210, 215), (240, 239), (255, 290),
              (270, 305), (285, 312), (300, 320), (330, 338), (360, 360)]


def strip_seen(sent: float) -> int:
    """The hue the strip shows when sent this one (STRIP_SEEN)."""
    h = sent % 360
    for (s0, v0), (s1, v1) in zip(STRIP_SEEN, STRIP_SEEN[1:]):
        if s0 <= h <= s1:
            return round(v0 + (v1 - v0) * (h - s0) / max(1, s1 - s0)) % 360
    return round(h) % 360


def strip_translate(hue: float) -> int:
    """The hue to send the strip so it shows this cover hue (the inverse of STRIP_SEEN)."""
    h = hue % 360
    if h >= 348 or h <= 10:
        return 0  # reds as pure red (a screen's slightly blue reds show pink on the LEDs)
    for (s0, v0), (s1, v1) in zip(STRIP_SEEN, STRIP_SEEN[1:]):
        if v0 <= h <= v1:
            return round(s0 + (s1 - s0) * (h - v0) / max(1, v1 - v0)) % 360
    return round(h) % 360


def strip_hue(h: int) -> int:
    """The table strip's own correction (on top of led_hue): its yellows and golds come out
    orange (a gold sent as 43 shows orange; the bulbs show it right), so they are sent further
    towards yellow."""
    pts = STRIP_YELLOWS
    if h <= pts[0][0] or h >= pts[-1][0]:
        return h
    for (a, a2), (b, b2) in zip(pts, pts[1:]):
        if a <= h <= b:
            return round(a2 + (b2 - a2) * (h - a) / (b - a))
    return h


def led_hue(hue: float) -> int:
    """A screen hue as the lights' hue: the LEDs show teals and blues differently from a screen."""
    h = hue % 360
    if h >= 348 or h <= 10:
        # Reds as pure red (a screen's slightly blue reds show as pink on the LEDs).
        h = 0
    # Measured against the desk: teal greens show bluer than on a screen (drawn toward green),
    # and sky to royal blues show cyan (drawn toward deep blue).
    for (a0, b0), (a1, b1) in zip(LED_HUES, LED_HUES[1:]):
        if a0 <= h <= a1:
            h = b0 + (b1 - b0) * (h - a0) / (a1 - a0)
            break
    return round(h) % 360


def light_hue(hue: float, translator: str = "") -> int:
    """The hue to send a light for this cover hue: "strip" the strip's own translator, "screen"
    the cover's hue as it is (a PC's RGB through OpenRGB: no LED correction), else led_hue."""
    if translator == "strip":
        return strip_translate(hue)
    if translator == "screen":
        return round(hue) % 360
    return led_hue(hue)


COVER_LEVEL_FLOOR = 0.5  # the glow for an all-black cover, as a share of full
WINDOW_DARK_DIM = 0.4    # how much a black part of the cover dims the segments it lights


def cover_level(palette: list) -> float:
    """How bright the glow is for a cover: full for a bright cover, down to an eighth for a mostly
    black one (Apple's background for it is dark too)."""
    lit = (palette[0].get("lit", 1.0) if palette else 1.0)
    return min(1.0, COVER_LEVEL_FLOOR + (1 - COVER_LEVEL_FLOOR) * (lit / 0.6) ** 1.5)


SPOT_WIDTH = 1  # an accent's spot: its place's segment and this many either side, along the run


def accent_places(accents: list, positions: dict, heights: dict, upper: set, landmarks: dict) -> list:
    """Each accent at the saved place (Stream Deck, IR blaster, phone stand, charger ..) nearest
    where it sits on the cover, biggest first, one accent a place."""
    import math

    places = []
    for name, seg in (landmarks or {}).items():
        if seg in positions and seg not in heights:
            places.append((name, seg, positions[seg], 0.2 if seg in upper else 0.75))
    out, free = [], list(places)
    for c in sorted(accents, key=lambda c: -c["weight"]):
        if not free:
            break
        p = min(free, key=lambda p: math.hypot(c["x"] - p[2], (c.get("y", 0.5) - p[3]) * ANCHOR_HEIGHT))
        free.remove(p)
        out.append(dict(c, place=p[0], seg=p[1]))
    return out


def accent_spots(accents: list, positions: dict, heights: dict, upper: set, landmarks: dict) -> dict:
    """segment -> colour for the accents' spots: full at the place, a little softer either side."""
    spots = {}
    for c in accent_places(accents, positions, heights, upper, landmarks):
        seg = c["seg"]
        run = [s for s in positions if s not in heights and ((s in upper) == (seg in upper))]
        near = sorted(run, key=lambda s: abs(positions[s] - positions[seg]))[: 1 + 2 * SPOT_WIDTH]
        for s in near:
            spots[s] = {"hue": c["hue"], "sat": c["sat"], "v": 100 if s == seg else 75}
    return spots


def desk_states(palette: list, positions: dict, heights: dict, upper: set, landmarks: dict,
                angle: float = 0.0, total: int = STRIP_SEGMENTS):
    """The desk's look for a cover: the run behind the monitor carries all the cover's colours,
    pinned to the saved places along it (Stream Deck, IR blaster, phone stand), with extra places
    between them so every colour has one; the run under the desk is a downglow of the dominant
    colour; each leg goes from the colour at its end of the back run down to the downglow.
    Returns (states, pinned) or ([], []) when the map has no back run."""
    import math

    back = sorted(seg for seg in positions if seg in upper and seg not in heights)
    if not palette or not back:
        return [], []
    # Accents (small strong colours: a sunset, a logo) are lit as spots at the desk's saved
    # places; the rest fill the runs.
    highlights = [c for c in palette if c.get("accent") and c["sat"] > 0]
    main = [c for c in palette if c not in highlights]
    if not [c for c in main if c["sat"] > 0]:
        if highlights and sum(c.get("share", 1) for c in highlights) < NEUTRAL_ACCENT_SHARE:
            # A black-and-white cover with a small strong colour (a red logo): the desk in a soft
            # neutral, the colour only as highlights, as Apple's grey background with its streak.
            main = [{"hue": 0, "sat": 0, "weight": 1.0, "x": 0.5, "y": 0.5, "lit": highlights[0].get("lit", 1.0)}]
        else:
            # The accents are the cover's only colours: they fill the runs instead.
            highlights, main = [], palette
    coloured = [c for c in main if c["sat"] > 0]
    dominant = max(coloured or main, key=lambda c: c["weight"])
    whites = [c for c in main if c["sat"] == 0]
    if whites and max(c["weight"] for c in whites) >= 0.5:
        # A mostly white or silver cover: a soft neutral under the desk, its colours as pools.
        dominant = max(whites, key=lambda c: c["weight"])
    colours = sorted(main, key=lambda c: -c["weight"])[:5]
    if len([c for c in colours if c["sat"] > 0]) <= 1 and colours[0]["sat"] > 0:
        # One colour: its neighbouring shades along the back run (as Apple's background turns a
        # single green into deep and light greens), so the desk is never one flat wash.
        base = max(colours, key=lambda c: c["sat"])
        colours = [dict(base, hue=(base["hue"] + turn) % 360, weight=base["weight"] / 3, x=x)
                   for turn, x in ((-14, 0.1), (0, 0.5), (-6, 0.9))] + [c for c in colours if c["sat"] == 0]
    # The back run's places: its landmarks, then midpoints until every colour has one.
    xs = sorted({positions[seg] for seg in (landmarks or {}).values() if seg in back})
    if not xs:
        xs = [positions[back[0]], positions[back[-1]]]
    places = [(f"x{x:.2f}", x, 0.2) for x in xs]
    while len(places) < len(colours):
        gaps = [(places[i + 1][1] - places[i][1], i) for i in range(len(places) - 1)]
        if not gaps:
            break
        _, i = max(gaps)
        mid = (places[i][1] + places[i + 1][1]) / 2
        places.insert(i + 1, (f"x{mid:.2f}", mid, 0.2))
    names = {positions[seg]: name for name, seg in (landmarks or {}).items() if seg in back}
    places = [(names.get(x, f"between {x:.2f}"), x, y) for _, x, y in places]
    # Every colour gets a place, in the cover's left-to-right order; extra places take the nearest.
    if len(colours) == len(places):
        # One colour a place: the cover's colours in their left-to-right order.
        pinned = [dict(c, x=p[1], y=p[2], anchor=i, place=p[0])
                  for i, (c, p) in enumerate(zip(sorted(colours, key=lambda c: c["x"]), places))]
    else:
        pinned = anchor_palette(colours, places)
    by_segment = {}
    for seg in back:
        by_segment[seg] = blob_colour(pinned, positions[seg], 0.2, angle)
    down = {"hue": dominant["hue"], "sat": dominant["sat"], "v": 100}
    # Under the desk: the dominant colour fills the run, with each other colour as a pool under
    # its place behind the monitor (dimming where contrasting colours meet), and a slow wave of
    # brightness travelling along it.
    accents = [c for c in pinned if (c["hue"], c["sat"]) != (dominant["hue"], dominant["sat"])]
    # Accents from the cover's lower half pool under the desk too, where they sit across it.
    accents += [dict(c, anchor=len(accents) + i) for i, c in enumerate(highlights) if c.get("y", 0.5) >= 0.5]
    wave_at = angle / BLOB_SWIRL * UNDER_WAVE_TRAVEL if BLOB_SWIRL else 0.0

    def under_colour(seg, x):
        sway = angle / BLOB_SWIRL * ANCHOR_SWAY if BLOB_SWIRL else 0.0
        entries, weights = [down], [UNDER_BASE]
        for c in accents:
            cx = c["x"] - sway * (1 if c["anchor"] % 2 else -1)
            entries.append(c)
            weights.append(math.exp(-((x - cx) ** 2) / (2 * UNDER_POOL * UNDER_POOL)))
        c = dict(_two_colours(entries, weights, sum(weights)))
        wave = 0.5 + 0.5 * math.cos(2 * math.pi * (x - wave_at) / UNDER_WAVE_LENGTH)
        c["v"] = max(10, round(c.get("v", 100) * (1 - UNDER_WAVE_DEPTH * wave)))
        return c

    ends = {0: blob_colour(pinned, positions[back[0]], 0.2, angle), 1: blob_colour(pinned, positions[back[-1]], 0.2, angle)}
    for seg, x in positions.items():
        if seg in by_segment:
            continue
        if seg in heights:
            top = dict(ends[0 if x < 0.5 else 1], v=100)
            # The floor end: the glow under the desk at that side (its pools included).
            floor = dict(under_colour(None, 0.0 if x < 0.5 else 1.0), v=100)
            h = heights[seg]
            w_top, w_down = math.exp(-(h / 0.45) ** 2), math.exp(-((1 - h) / 0.45) ** 2)
            by_segment[seg] = _two_colours([top, floor], [w_top, w_down], w_top + w_down)
        else:
            by_segment[seg] = under_colour(seg, x)
    spots = accent_spots(highlights, positions, heights, upper, landmarks)
    for seg, c in spots.items():
        by_segment[seg] = c
    if spots:
        pinned = pinned + [dict(c, place=f"spot {c['place']}") for c in accent_places(highlights, positions, heights, upper, landmarks)]
    # A mostly dark cover glows dimmer, as Apple's backgrounds do (never below a third).
    level = cover_level(palette)
    states = [
        [led_hue(c["hue"]), c["sat"], max(5, round(c.get("v", 100) * level * (NEUTRAL_LEVEL if c["sat"] == 0 else 1))), 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]
    return states, pinned


def blob_states(palette: list, positions: dict, heights: dict, upper: set, angle: float = 0.0,
                total: int = STRIP_SEGMENTS) -> list:
    """One colour per segment from blob_colour, the desk taken as the cover enlarged: the run
    behind the monitor near its top, the run under the desk below the middle, the legs from the
    top down to the floor."""
    by_segment = {}
    for seg, x in positions.items():
        if seg in heights:
            y = 0.3 + 0.7 * heights[seg]
        elif seg in upper:
            y = 0.2
        else:
            y = 0.6
        by_segment[seg] = blob_colour(palette, x, y, angle)
    if not by_segment:
        return []
    return [
        [c["hue"], c["sat"], c.get("v", 100), 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]


def cover_slices(data: bytes, ranges: list) -> list:
    """For each (top, bottom) range of the cover's height (0 top, 1 bottom), the whole width's
    strongest colour (None when it has none): for the single-colour lights."""
    pixels = _cover_pixels_xy(data)
    return [_band_colour([(r, g, b) for x, y, r, g, b in pixels if y0 <= y < y1]) for y0, y1 in ranges]


def _along(bands: list, at: float) -> dict:
    """The colour at a point 0-1 along a list of colours, blended between the two nearest."""
    at = min(max(at, 0.0), 1.0) * (len(bands) - 1)
    i = min(int(at), len(bands) - 2) if len(bands) > 1 else 0
    t = at - i
    a, b = bands[i], bands[min(i + 1, len(bands) - 1)]
    if a["sat"] == 0 or b["sat"] == 0:
        return {"hue": (a if a["sat"] else b)["hue"], "sat": round(a["sat"] + (b["sat"] - a["sat"]) * t)}
    return _mix(a, b, t)


def field_states(field: dict, positions: dict, upper: set, phase: float = 0.0, total: int = STRIP_SEGMENTS, heights: dict = None) -> list:
    """One colour per segment from the cover field: each segment's place across the desk (shifted
    by phase, for the slow drift) picks between the two nearest columns, blended; the upper run
    takes the cover's top half, the rest its bottom half."""
    by_segment = {}
    heights = heights or {}
    for seg, x in positions.items():
        edge = field.get("left" if x < 0.5 else "right")
        if seg in heights and edge:
            # A leg: the cover's edge on that side, top to bottom.
            by_segment[seg] = _along(edge, heights[seg])
            continue
        bands = field["top" if seg in upper else "bottom"]
        if not bands or not bands[0]:
            continue
        at = min(max(x + phase, 0.0), 1.0) * (len(bands) - 1)
        i = min(int(at), len(bands) - 2) if len(bands) > 1 else 0
        t = at - i
        a, b = bands[i], bands[min(i + 1, len(bands) - 1)]
        if a["sat"] == 0 or b["sat"] == 0:
            c = dict(a if t < 0.5 else b)
            c["sat"] = round(a["sat"] + (b["sat"] - a["sat"]) * t)
            c["hue"] = (a if a["sat"] else b)["hue"]
        else:
            c = _mix(a, b, t)
        by_segment[seg] = c
    if not by_segment:
        return []
    return [
        [c["hue"], c["sat"], 100, 0]
        for c in (by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total))
    ]


def _mix(a, b, t):
    """Between two light colours (the hue the short way round)."""
    dh = ((b["hue"] - a["hue"] + 180) % 360) - 180
    return {"hue": round(a["hue"] + dh * t) % 360, "sat": round(a["sat"] + (b["sat"] - a["sat"]) * t)}


def placed_states(palette: list, positions: dict, total: int = STRIP_SEGMENTS) -> list:
    """Colours by where each segment sits across the desk (positions: segment -> 0 left to 1
    right, as seen from the seat; 0.5 the centre): the palette laid left to right as on the
    cover, each taking a width by how much of the cover it fills, blended where two meet."""
    colours = sorted(palette, key=lambda c: c["x"])
    if not colours or not positions:
        return []
    total_weight = sum(c["weight"] for c in colours) or 1
    # Each colour at least 8 % of the width.
    widths = [max(0.08, c["weight"] / total_weight) for c in colours]
    scale = 1 / sum(widths)
    edges, at = [], 0.0
    for w in widths[:-1]:
        at += w * scale
        edges.append(at)
    blend = 0.05

    def colour_at(x):
        i = sum(1 for e in edges if x >= e)
        c = colours[i]
        # Near an edge: part way to the neighbour.
        if i < len(edges) and edges[i] - x < blend:
            return _mix(c, colours[i + 1], 0.5 * (1 - (edges[i] - x) / blend))
        if i > 0 and x - edges[i - 1] < blend:
            return _mix(c, colours[i - 1], 0.5 * (1 - (x - edges[i - 1]) / blend))
        return c

    by_segment = {seg: colour_at(min(1.0, max(0.0, x))) for seg, x in positions.items()}
    states = []
    for seg in range(total):
        c = by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))]
        states.append([c["hue"], c["sat"], 100, 0])
    return states


def strip_states_rows(palette: list, rows: list, total: int = STRIP_SEGMENTS) -> list:
    """Every run of the strip (rows: each its visible segments, left to right from the seat)
    takes the same colours at the same place; other segments the nearest coloured one."""
    by_segment = {}
    for order in rows:
        states = _row_states(palette, order, total)
        for seg in order:
            by_segment[seg] = states[seg]
    if not by_segment:
        return []
    return [by_segment.get(seg) or by_segment[min(by_segment, key=lambda v: abs(v - seg))] for seg in range(total)]


def _row_states(palette: list, order: list, total: int = STRIP_SEGMENTS) -> list:
    """One colour per segment: the palette ordered as on the cover (left to right), each given a
    share of the visible segments (in order, as seen from the seat) by how much of the cover it
    fills, a soft blend where two meet; hidden segments take the nearest visible colour."""
    colours = sorted(palette, key=lambda c: c["x"])
    n = len(order)
    if not colours or not n:
        return []
    # Shares by weight (each at least two segments), by largest remainder.
    raw = [max(2, c["weight"] * n) for c in colours]
    scale = n / sum(raw)
    exact = [r * scale for r in raw]
    counts = [int(e) for e in exact]
    for i in sorted(range(len(exact)), key=lambda i: exact[i] - counts[i], reverse=True)[: n - sum(counts)]:
        counts[i] += 1
    along = []
    for c, count in zip(colours, counts):
        along += [c] * count
    # Blend over two segments either side of each meeting point.
    blended = list(along)
    edge = 0
    for i, count in enumerate(counts[:-1]):
        edge += count
        a, b = colours[i], colours[i + 1]
        for offset, t in ((-2, 0.2), (-1, 0.4), (0, 0.6), (1, 0.8)):
            j = edge + offset
            if 0 <= j < n and min(counts[i], counts[i + 1]) >= 4:
                blended[j] = _mix(a, b, t)
    by_segment = {seg: blended[i] for i, seg in enumerate(order)}
    visible = sorted(by_segment)
    states = []
    for seg in range(total):
        c = by_segment.get(seg) or by_segment[min(visible, key=lambda v: abs(v - seg))]
        states.append([c["hue"], c["sat"], 100, 0])
    return states


FLOOR_WHITE_SHARE = 0.003  # a one-colour cover with this much white: Footwell a dim white (else off)
FLOOR_WHITE_LEVEL = 0.4    # .. at this much of its usual level
UNDER_DISTINCT = 60  # glow colours under the desk this far apart in hue are separate colours


def hue_apart(a: float, b: float) -> float:
    return min(abs(a - b) % 360, 360 - abs(a - b) % 360)


def floor_colour(bottom: dict, front: dict, palette: list):
    """The Footwell's colour: a layer of its own under the desk's glow. The cover's bottom if that
    differs from the table front's colour; else the cover's next colour (Led Zeppelin II's
    yellow under its blue); else the bottom's colour as it is. None if there is none."""
    def far(a, b):
        return min(abs(a - b), 360 - abs(a - b)) > 40

    has_bottom = not bottom.get("empty") and bottom.get("sat", 0) > 0
    has_front = not front.get("empty") and front.get("sat", 0) > 0
    if has_bottom and (not has_front or far(bottom["hue"], front["hue"])):
        return {"hue": bottom["hue"], "sat": bottom["sat"]}
    if has_front:
        for c in sorted((c for c in palette if c["sat"] > 0), key=lambda c: -c["weight"]):
            if far(c["hue"], front["hue"]) and c["weight"] >= 0.05:
                return {"hue": c["hue"], "sat": max(c["sat"], 85 if 35 <= c["hue"] <= 75 else 70)}
    if has_bottom:
        return {"hue": bottom["hue"], "sat": bottom["sat"]}
    return None


# The desk ---------------------------------------------------------------------


class Desk:
    """The saved desk calibration (strip-map.json) and the lights that follow the cover
    (album-lights.json), read fresh for every cover."""

    def __init__(self, folder: Path) -> None:
        self.map_file = folder / "strip-map.json"
        self.extra_file = folder / "album-lights.json"

    def _map(self) -> dict:
        try:
            return json.loads(self.map_file.read_text())
        except (OSError, ValueError):
            return {}

    def read(self) -> dict:
        saved = self._map()

        def ints(d):
            try:
                return {int(k): v for k, v in (d or {}).items()}
            except (TypeError, ValueError, AttributeError):
                return {}

        rows = saved.get("rows") or ([saved["order"]] if saved.get("order") else None)
        return {
            "positions": {k: float(v) for k, v in ints(saved.get("positions")).items()},
            "heights": {k: float(v) for k, v in ints(saved.get("heights")).items()},
            "upper": {int(s) for s in (saved.get("upper") or [])},
            "landmarks": {str(k): int(v) for k, v in (saved.get("landmarks") or {}).items() if isinstance(v, int)},
            "spans": {str(k): [int(v[0]), int(v[1])] for k, v in (saved.get("spans") or {}).items()
                      if isinstance(v, list) and len(v) == 2},
            "rows": [[int(s) for s in row] for row in rows if row] if rows else [list(range(STRIP_SEGMENTS))],
        }

    def extras(self) -> list:
        """[(name, colour rank, (top, bottom) band or None, level, translator)] from album-lights.json."""
        try:
            listed = json.loads(self.extra_file.read_text()).get("extra") or []
        except (OSError, ValueError, AttributeError):
            return []
        out = []
        for entry in listed:
            name = str(entry.get("name", ""))
            if not name:
                continue
            band = entry.get("band")
            band = (float(band[0]), float(band[1])) if isinstance(band, list) and len(band) == 2 else None
            level = entry.get("level")
            level = min(1.0, max(0.05, float(level))) if isinstance(level, (int, float)) else EXTRA_LEVEL
            # "translator": "strip" uses the strip's measured translator for this light's hue; "screen"
            # sends the cover's hue as it is (the PC, through OpenRGB).
            out.append((name, max(1, int(entry.get("colour", 1))), band, level, str(entry.get("translator", ""))))
        return out


def strip_states(palette: list, field: dict, desk: dict, phase: float = 0.0):
    """The strip's 50 states for the cover, and the colours at the saved places (for the log)."""
    positions, heights, upper = desk["positions"], desk["heights"], desk["upper"]
    landmarks, spans = desk["landmarks"], desk["spans"]
    angle = phase * BLOB_SWIRL / ALBUM_DRIFT_SWING
    if positions:
        states, pinned = map_states(palette, field, positions, heights, upper, landmarks, angle, spans=spans)
        if not states:
            states, pinned = desk_states(palette, positions, heights, upper, landmarks, angle)
        if states:
            return states, pinned
        places = desk_anchors(landmarks, positions, heights, upper)
        pinned = anchor_palette(palette, places)
        return blob_states(pinned or palette, positions, heights, upper, angle), [
            {"place": c["place"], "hue": c["hue"]} for c in (pinned or []) if "place" in c]
    return strip_states_rows(palette, desk["rows"]), []


def under_hues(states: list, desk: dict) -> list:
    """The glow under the desk as its distinct colours, [(hue, sat)] biggest first: hues at
    least UNDER_DISTINCT apart, each on at least a quarter of the run. Hues as they are seen
    (the strip is sent translated hues), so the other lights take the colour itself."""
    positions, upper, heights = desk["positions"], desk["upper"], desk["heights"]
    under = [g for g in positions if g not in upper and g not in heights and g < len(states)]
    groups = []
    for g in under:
        h, sat = strip_seen(states[g][0]), states[g][1]
        if sat <= 0:
            continue
        group = next((gr for gr in groups if hue_apart(gr[0], h) < UNDER_DISTINCT), None)
        if group:
            group[2] += 1
        else:
            groups.append([h, sat, 1])
    big = [gr for gr in sorted(groups, key=lambda gr: -gr[2]) if gr[2] >= 0.25 * max(len(under), 1)]
    return [(gr[0], gr[1]) for gr in big]


FRONT_MIN_SHARE = 0.1  # the table front takes the under-desk colour only if the cover has this much of it
FRONT_WHITE_SHARE = 0.25  # .. else a cover this white (share of white pixels) gives it a soft white
FRONT_WHITE_LEVEL = 0.4   # .. at this much of its level


def light_decision(palette: list, field: dict, states: list, desk: dict, rank: int, band, level: float,
                   translator: str = "") -> dict:
    """What one of the other lights does for this cover: {"off": why} or {"hue", "sat",
    "brightness"} (hue as the lights take it)."""
    by_weight = sorted(palette, key=lambda c: -c["weight"])
    pixels = (field or {}).get("pixels")
    c = (blob_colour(palette, 0.5, (band[0] + band[1]) / 2) if band else None) or by_weight[min(rank, len(by_weight)) - 1]
    if rank == 1 and pixels and not neutral_cover(palette):
        # Table front lights the floor under the desk with the run there: the cover's biggest
        # colour, which the gradient on that run mixes with.
        whole = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
        if not whole.get("empty") and whole["sat"] > 0:
            c = {"hue": whole["hue"], "sat": max(whole["sat"], 70)}
    neutral = neutral_cover(palette)
    if rank == 1 and not neutral:
        # Table front washes over the glow under the desk: it takes that glow's own colour, and
        # is off when the glow there is two or more colours (it would drown them).
        hues = under_hues(states, desk)
        if len(hues) >= 2:
            return {"off": f"the glow under the desk is {len(hues)} colours"}
        if hues:
            # The front floods the floor: only with a main colour of the cover, never an accent
            # the glow under the desk happens to show (a small red title on a cream cover).
            share = sum(c["weight"] for c in palette if c["sat"] > 0 and hue_apart(c["hue"], hues[0][0]) < UNDER_DISTINCT)
            if share < FRONT_MIN_SHARE:
                # A mostly white cover (Some Girls): a soft white instead, lower.
                white = sum(1 for _x, _y, _h, s_, v in pixels if s_ < 0.15 and v > 0.7) / max(len(pixels), 1) if pixels else 0
                if white >= FRONT_WHITE_SHARE:
                    return {"hue": 0, "sat": 0, "brightness": round(100 * level * FRONT_WHITE_LEVEL)}
                return {"off": "the glow under the desk is an accent of the cover"}
        if hues and hue_apart(c["hue"], hues[0][0]) >= 40:
            c = {"hue": hues[0][0], "sat": hues[0][1]}
    if neutral:
        # A black-and-white cover: soft white, and the floor dark when its bottom is.
        c = {"hue": 0, "sat": 0}
    if band and band[0] >= 0.6 and pixels:
        # The floor light (Footwell): a layer under the legs and the glow under the desk, the
        # cover's bottom across its width; off where the cover's bottom is dark.
        bottom = map_colour(pixels, palette, 0.0, 1.0001, band[0], 1.0001)
        if bottom.get("v", 100) < FLOOR_DARK:
            return {"off": "the cover's bottom is dark"}
        coloured = [p for p in palette if p["sat"] > 0]
        if not neutral and len(coloured) == 1:
            # A one-colour cover: the floor is not more of it. Its white (a logo, a title) as a
            # dim white when it has some; otherwise the floor is off.
            white = sum(1 for _x, _y, _h, s_, v in pixels if s_ < 0.15 and v > 0.7) / max(len(pixels), 1)
            if white < FLOOR_WHITE_SHARE:
                return {"off": "a one-colour cover"}
            c = {"hue": 0, "sat": 0}
            level = level * FLOOR_WHITE_LEVEL
            neutral = True
        front = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
        other = floor_colour(bottom, front, palette)
        if neutral:
            pass
        elif other:
            c = other
        else:
            whole = map_colour(pixels, palette, 0.0, 1.0001, 0.0, 1.0001, narrow=True)
            if not whole.get("empty") and whole["sat"] > 0:
                c = {"hue": whole["hue"], "sat": max(whole["sat"], 70)}
    # Each light at its "level" of full brightness (table front full, Footwell lower).
    hue = light_hue(c["hue"], translator)
    return {"hue": hue, "sat": c["sat"],
            "brightness": round(100 * level * (NEUTRAL_LEVEL if c["sat"] == 0 else 1))}


DARK_COVER_SHARE = 0.9  # a cover this dark (share of black pixels) shows only spots ..
DARK_SPOT_LIT = 0.1     # .. where its lit parts are (pixels at least this bright)
DARK_SPOT_MIN = 0.04    # .. an area with at least this share of them (and 3 pixels) lights its spot
# The cover in six areas (thirds across, halves down), each lighting one segment: the top row
# behind the monitor at the saved places, the bottom row under the desk below them.
DARK_SPOT_PLACES = ("streamdeck", "irblaster", "phonestand")
DARK_SPOT_LINE = 0.15  # a lower area's pixels this close below the middle line belong to the shape above


def dark_spots(palette: list, field: dict, desk: dict):
    """A nearly black cover with its colour in a few places (Metallica's black album): those
    places as single segments, the rest of the strip off. (states, pinned) or None."""
    import math

    pixels = (field or {}).get("pixels") or []
    positions, upper, heights, landmarks = desk["positions"], desk["upper"], desk["heights"], desk["landmarks"]
    coloured = [c for c in palette if c["sat"] > 0]
    if not pixels or not positions or not coloured:
        return None
    if sum(1 for *_, v in pixels if v < MAP_DARK) < DARK_COVER_SHARE * len(pixels):
        return None
    lit = [(x, y, h, s_) for x, y, h, s_, v in pixels if v >= DARK_SPOT_LIT]
    if not lit:
        return None
    areas = {}
    heights_of = {}
    for x, y, h, s_ in lit:
        key = (min(2, int(x * 3)), min(1, int(y * 2)))
        areas.setdefault(key, []).append((h, s_))
        heights_of.setdefault(key, []).append(y)
    under = [seg for seg in positions if seg not in upper and seg not in heights]
    main = max(coloured, key=lambda c: c["weight"])
    states = [[0, 0, 0, 0] for _ in range(STRIP_SEGMENTS)]
    pinned = []
    for (col, row), members in sorted(areas.items()):
        if len(members) < 3 or len(members) < DARK_SPOT_MIN * len(lit):
            continue
        # One shape across an area's edge (a snake reaching into the middle third): the smaller
        # part beside a much bigger one in the same row belongs to it.
        if any(len(areas.get((col + d, row), [])) >= 2 * len(members) for d in (-1, 1)):
            continue
        # One shape across the middle line (an eye in the centre): behind the monitor only, its
        # lower part (just below the line, no bigger than the upper) is the same shape.
        if row == 1:
            near_line = sum(1 for y in heights_of[(col, row)] if y < 0.5 + DARK_SPOT_LINE)
            if near_line >= 0.6 * len(members) and len(areas.get((col, 0), [])) >= 0.8 * near_line:
                continue
        place = DARK_SPOT_PLACES[col]
        top = landmarks.get(place)
        if top is None or top not in positions:
            continue
        if row == 0:
            seg = top
        else:
            if not under:
                continue
            seg = min(under, key=lambda g: abs(positions[g] - positions[top]))
        # The area's own colour when the cover has more than one, else the cover's colour.
        colour = main
        tinted = [(h, s_) for h, s_ in members if s_ >= 0.05]
        if len(coloured) > 1 and tinted:
            hue = math.degrees(math.atan2(sum(math.sin(math.radians(h)) * s_ for h, s_ in tinted),
                                          sum(math.cos(math.radians(h)) * s_ for h, s_ in tinted))) % 360
            colour = min(coloured, key=lambda c: hue_apart(c["hue"], hue))
        if seg < STRIP_SEGMENTS:
            states[seg] = [strip_translate(colour["hue"]), colour["sat"], STRIP_LEVEL, 0]
            pinned.append({"place": place + ("" if row == 0 else " (under)"), "hue": colour["hue"]})
    if not pinned:
        return None
    return states, pinned


GAP_DARK_SHARE = 0.75   # a cover this dark (share of black pixels) ..
GAP_COLOUR_SHARE = 0.05  # .. with this little colour in it (bright, saturated pixels) shows gaps:
GAP_MIN = 0.02           # .. a segment stays lit only where its part of the cover has this much colour
GAP_WINDOW = 0.05        # .. reading this far either side of its place (of the width)


def dark_gaps(states: list, field: dict, desk: dict, palette: list):
    """A dark cover with a little colour (ELO's gold logo on a night sky): the strip as usual,
    but off wherever its part of the cover has no colour, so the colour shows only where it is.
    The states with the gaps, or None."""
    pixels = (field or {}).get("pixels") or []
    positions, upper, heights = desk["positions"], desk["upper"], desk["heights"]
    if not pixels or not positions or not states:
        return None
    if sum(1 for *_, v in pixels if v < MAP_DARK) < GAP_DARK_SHARE * len(pixels):
        return None

    def coloured(p):
        return p[4] >= 0.35 and p[3] >= 0.25

    if sum(1 for p in pixels if coloured(p)) >= GAP_COLOUR_SHARE * len(pixels):
        return None
    out = [list(st) for st in states]
    lit = 0
    for seg, x in positions.items():
        if seg >= len(out):
            continue
        if seg in heights:
            y = 0.15 + 0.85 * heights[seg]
            reach = LEG_EDGE + LEG_FLARE * heights[seg]
            x0, x1 = (0.0, reach) if x < 0.5 else (1.0 - reach, 1.0001)
            y0, y1 = y - 0.08, y + 0.08
        elif seg in upper:
            x0, x1, y0, y1 = x - GAP_WINDOW, x + GAP_WINDOW, 0.0, BACK_DEPTH
        else:
            x0, x1, y0, y1 = x - GAP_WINDOW, x + GAP_WINDOW, 0.35, 1.0001
        part = [p for p in pixels if x0 <= p[0] < x1 and y0 <= p[1] < y1]
        if part and sum(1 for p in part if coloured(p)) >= GAP_MIN * len(part):
            lit += 1
        else:
            out[seg] = [0, 0, 0, 0]
    if not lit:
        return None
    # The IR blaster is the centre: a run with one lit patch has it centred there (behind the
    # monitor on the blaster, under the desk on the segment below it), as wide on both sides.
    centre = (desk.get("landmarks") or {}).get("irblaster")
    if centre is not None and centre in positions:
        under = [g for g in positions if g not in upper and g not in heights]
        below = min(under, key=lambda g: abs(positions[g] - positions[centre])) if under else None
        for run, mid in ((sorted(g for g in upper if g in positions), centre), (sorted(under), below)):
            if mid is None:
                continue
            lit_run = [g for g in run if g < len(out) and out[g][2]]
            patches = []
            for g in lit_run:
                if patches and run.index(g) == run.index(patches[-1][-1]) + 1:
                    patches[-1].append(g)
                else:
                    patches.append([g])
            if len(patches) != 1:
                continue
            patch = patches[0]
            colour = list(out[patch[len(patch) // 2]])
            i = run.index(mid)
            # As wide each side as it was: two lit become three (the blaster and one each side);
            # one beside the blaster lights the other side too.
            reach = max(abs(run.index(g) - i) for g in patch)
            half = max(len(patch) // 2, reach if reach <= 1 + len(patch) // 2 else 0)
            for g in patch:
                out[g] = [0, 0, 0, 0]
            for g in run[max(0, i - half):i + half + 1]:
                out[g] = list(colour)
    # A one-colour cover: every lit segment its colour, full (no paler shades between).
    coloured_palette = [c for c in palette if c["sat"] > 0]
    if len(coloured_palette) == 1:
        c = coloured_palette[0]
        for g, st in enumerate(out):
            if st[2]:
                out[g] = [strip_translate(c["hue"]), c["sat"], STRIP_LEVEL, 0]
    return out


SPECTRUM_FAMILIES = 6     # a dark cover's colours in at least this many hue families (30 degrees) ..
SPECTRUM_SPAN = 180       # .. from red round to at least this hue ..
SPECTRUM_ORDER = 0.6      # .. lying in hue order across the cover (correlation of place with hue)
RAINBOW_ANCHORS = (0, 30, 58, 120, 180, 230, 270)  # red, orange, yellow, green, cyan, blue, violet
SPECTRUM_DARK = 0.75      # .. on a cover this dark: a prism's rainbow, drawn as a rainbow


def spectrum(field):
    """A dark cover whose colour is a rainbow (a prism's spectrum): its hues in order, red first
    (the median hue of each family present), or None."""
    pixels = (field or {}).get("pixels") or []
    if not pixels or sum(1 for *_, v in pixels if v < MAP_DARK) < SPECTRUM_DARK * len(pixels):
        return None
    families = {}
    for x, y, h, s_, v in pixels:
        if s_ >= 0.3 and v >= 0.3 and (h < 285 or h >= 345):
            k = int(((h + 15) % 360) // 30)
            families.setdefault(k, []).append((((h + 15) % 360) - 15, x, y))
    families = {k: f for k, f in families.items() if len(f) >= 2}
    if len(families) < SPECTRUM_FAMILIES or 0 not in families or max(families) * 30 < SPECTRUM_SPAN:
        return None
    keys = sorted(families)
    # The families in hue order lie in order across the cover (down or across it).
    def corr(a, b):
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        da = sum((x - ma) ** 2 for x in a) ** 0.5
        db = sum((x - mb) ** 2 for x in b) ** 0.5
        return 0 if not da or not db else sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (da * db)
    order = max(abs(corr(keys, [sum(p[i] for p in families[k]) / len(families[k]) for k in keys]))
                for i in (1, 2))
    if order < SPECTRUM_ORDER:
        return None
    hues = []
    for k in keys:
        hs = sorted(p[0] for p in families[k])
        hues.append(round(hs[len(hs) // 2]) % 360)
    return hues


def spectrum_states(states: list, hues: list, desk: dict):
    """The rainbow between the TV legs (left red, right blue), the rest of the run behind the
    monitor off; under the desk as it was."""
    span = (desk.get("spans") or {}).get("tvstands")
    upper = desk.get("upper") or []
    if not span or not states:
        return None
    a, b = sorted(span)
    segs = [g for g in range(a, b + 1) if g < len(states)]
    if len(segs) < 3:
        return None
    out = [list(st) for st in states]
    for g in upper:
        if g < len(out):
            out[g] = [0, 0, 0, 0]
    # The rainbow's own colours first (the cover's hue nearest each), then the cover's others
    # where they fill the widest gaps; red to blue in order.
    chosen = []
    for anchor in RAINBOW_ANCHORS:
        if anchor > max(hues) + 20:
            break
        near = min((h for h in hues if h not in chosen), key=lambda h: abs(h - anchor), default=None)
        if near is not None and abs(near - anchor) <= 30 and len(chosen) < len(segs):
            chosen.append(near)
    while len(chosen) < len(segs) and len(chosen) < len(hues):
        chosen.append(max((h for h in hues if h not in chosen), key=lambda h: min(abs(h - c) for c in chosen)))
    chosen.sort()
    for i, g in enumerate(segs):
        hue = chosen[round(i * (len(chosen) - 1) / (len(segs) - 1))]
        out[g] = [strip_translate(hue), 100, STRIP_LEVEL, 0]
    return out


PASTEL_REACH = 0.85  # a pastel cover's colours spread from the centre (inner) out to this (of half the run)
PASTEL_BACKGROUND_SAT = 75  # its background (a cream: gold on the lights, as Apple's backdrop shows it)


def pastel_background(pixels: list):
    """A pastel cover's background hue (its pale pixels' tint), or None if it is a true white."""
    hues = sorted(h for h, s_, v in (_hsv(r, g, b) for _, _, r, g, b in pixels)
                  if v >= PALE_V and 0.05 <= s_ < PALE_S)
    if len(hues) < 0.3 * len(pixels):
        return None
    return hues[len(hues) // 2]


def pastel_states(palette: list, desk: dict, total: int = STRIP_SEGMENTS, background=None, pixels=None):
    """A pastel cover (a cream sleeve with a mint and a lavender shape): its colours as a gradient
    centred on the IR blaster, the smallest colour (the inner shape) in the middle and the biggest
    outside (legs too); between two colours the hues between them. None if it has no colour."""
    colours = sorted((c for c in palette if c["sat"] > 0), key=lambda c: c["weight"])
    positions, upper, heights = desk["positions"], set(desk["upper"]), desk["heights"]
    if not colours or not positions:
        return None
    centre = positions.get((desk.get("landmarks") or {}).get("irblaster"), 0.5)
    hues = [c["hue"] for c in colours] + ([background] if background is not None else [])

    sats = [100] * len(colours) + ([PASTEL_BACKGROUND_SAT] if background is not None else [])

    def at(d):
        """(hue, sat) at this distance from the centre: neighbouring colours blend when close on
        the wheel (lavender into mint through blue), otherwise they meet at an edge (no lime
        between mint and gold)."""
        if len(hues) == 1:
            return hues[0], sats[0]
        t = min(1.0, d / PASTEL_REACH) * (len(hues) - 1)
        i = min(int(t), len(hues) - 2)
        a, b = hues[i], hues[i + 1]
        dh = ((b - a + 180) % 360) - 180
        f = t - i
        if abs(dh) > 90:
            return (a, sats[i]) if f < 0.5 else (b, sats[i + 1])
        return (a + dh * f) % 360, round(sats[i] + (sats[i + 1] - sats[i]) * f)

    out = [[0, 0, 0, 0] for _ in range(total)]
    for seg, x in positions.items():
        if seg >= total:
            continue
        if seg in heights and pixels:
            # A leg: its edge of the cover top to bottom (the left edge on the left leg): the
            # cover's colour there where a shape reaches the edge, else the background.
            y = 0.15 + 0.85 * heights[seg]
            reach = LEG_EDGE + LEG_FLARE * heights[seg]
            x0, x1 = (0.0, reach) if x < 0.5 else (1.0 - reach, 1.0001)
            part = [p for p in pixels if x0 <= p[0] < x1 and y - 0.08 <= p[1] < y + 0.08]
            shapes = [p for p in part if p[3] >= 0.3]
            if part and len(shapes) >= 0.2 * len(part):
                near = min(range(len(colours)), key=lambda i: sum(
                    min(abs(p[2] - colours[i]["hue"]), 360 - abs(p[2] - colours[i]["hue"])) for p in shapes))
                out[seg] = [strip_translate(colours[near]["hue"]), 100, STRIP_LEVEL, 0]
            else:
                hue, sat = (background, PASTEL_BACKGROUND_SAT) if background is not None else at(1.0)
                out[seg] = [strip_translate(hue), sat, STRIP_LEVEL, 0]
            continue
        d = 1.0 if seg in heights else min(1.0, abs(x - centre) / 0.5)
        hue, sat = at(d)
        out[seg] = [strip_translate(hue), sat, STRIP_LEVEL, 0]
    return out


def fold_warm_pixels(field, palette):
    """A gold cover with no orange or red colour of its own (its brick or wood in shade folded
    into the gold): its orange and red pixels read as that gold, so no segment shows an orange
    the cover does not have."""
    pixels = (field or {}).get("pixels")
    coloured = [c for c in palette if c["sat"] > 0]
    golds = [c for c in coloured if GOLD_FROM <= c["hue"] <= GOLD_TO]
    if not pixels or not golds:
        return field
    if any(c["hue"] < GOLD_FROM or c["hue"] >= 345 for c in coloured):
        return field
    gold = max(golds, key=lambda c: c["weight"])["hue"]
    return {**field, "pixels": [
        (x, y, gold, s_, v) if (h < GOLD_FROM or h >= 345) and s_ >= MAP_GREY else (x, y, h, s_, v)
        for x, y, h, s_, v in pixels]}


# The PC's RGB (through OpenRGB), LED by LED -------------------------------------
# The PC's side seen as a window onto the cover: each fan sits at a place on it and each of its
# LEDs (a ring) takes the colour of the cover just there. album-lights.json "openrgb" "layout"
# overrides PC_LAYOUT: {zone: [{"start", "leds", "at": [x, y], "r"} (a ring) or
# {"start", "leds", "from": [x, y], "to": [x, y]} (a line)]}; "turn": where LED 0 sits on a ring
# (0 the top, 0.25 the right ..), "dir": 1 clockwise, -1 the other way.
PC_LAYOUT = {
    # The intake fans (12 LEDs each): the cover's right edge. Chained from the bottom fan up
    # (seen in the calibration photo: 1st bottom, 2nd middle, 3rd top).
    # Each ring: LED 0 at "turn" (0 the top, 0.25 the right ..), counting clockwise as seen
    # (the direction test: intake LED 0 at about 7 o'clock, bottom fans at the back; the AIO's
    # pattern turned a quarter clockwise as seen, at the user's look).
    "ARGB_V2_1": [
        {"start": 0, "leds": 12, "at": [0.92, 5 / 6], "r": 0.08, "turn": 7 / 12},
        {"start": 12, "leds": 12, "at": [0.92, 0.5], "r": 0.08, "turn": 7 / 12},
        {"start": 24, "leds": 12, "at": [0.92, 1 / 6], "r": 0.08, "turn": 7 / 12},
    ],
    # The bottom fans (12 LEDs each): the cover's bottom edge, left to right as seen. Chained
    # middle first, then the left, then the right (the calibration photo).
    "ARGB_V2_3": [
        {"start": 0, "leds": 12, "at": [0.5, 0.92], "r": 0.08, "turn": 0},
        {"start": 12, "leds": 12, "at": [1 / 6, 0.92], "r": 0.08, "turn": 0},
        {"start": 24, "leds": 12, "at": [5 / 6, 0.92], "r": 0.08, "turn": 0},
    ],
    # The AIO (its fans and pump cap in parallel, 8 LEDs each): a circle around the whole cover.
    "ARGB_V2_2": [{"start": 0, "leds": 8, "at": [0.5, 0.5], "r": 0.33, "turn": 0.0, "dir": 1}],
    # The board (its 0x20 channel the AORUS logo) and the 12V header: off while the glow shows.
    "Motherboard": [],
    "12V RGB Strip": [],
}
PC_FAN_LEVEL = 0.6  # the intake and bottom fans' brightness: at full their white blades wash the
                    # colour out (too light); the AIO stays full
PC_FANS = ("ARGB_V2_1", "ARGB_V2_3")
STRIP_RED_PINK = (300, 350)  # a cover pink this side of red: its strip reds show it
STRIP_PINK_FROM = 330  # a strip crimson (330 up to red, the translator's pink) is red unless the cover has a pink
PC_PINK_FROM = 300  # a hue from 300 up to red is red on the PC, unless the cover has a pink
PC_BALANCE = {}  # per zone (red, green, blue) channel scales, none now: the PC's own hue
                 # correction already serves the logo (its blue turned down made it greener than the fans)
PC_NEAR_COVER = 40  # a place's hue this far from all the cover's and the desk's colours is noise (black)
PC_DOT_SIZE = 128     # the cover read this fine for the fans' dots
PC_DOTTED_DARK, PC_DOTTED_LIT = 0.6, 0.05  # a dotted cover: this much black, this much lit detail
PC_DOT_WINDOW = 0.025  # .. this far around each fan LED's place
PC_FAN_LIT = 0.3  # a fan LED lights where this share of its place has colour or light (else a dot off)
PC_FAN_WINDOW = 0.04  # a fan LED reads this far around its place (finer than the AIO's, so dots show)
PC_DOT_LIT = 1  # a fan keeps its LEDs over black off (dotted) while this many of its own are lit
PC_AIO_MIN_SAT = 60  # the AIO's colours at least this saturated (else the cover's own)
PC_WHITE_HALF = 0.5  # a fan this much white is all white (white and a colour mix to pink in it)
PC_WINDOW = 0.08  # each LED reads this far around its place on the cover (of the cover's side)


# The PC's own hue correction (its fans, AIO and logo show teals bluer still than the room's
# lights): screen hue -> hue to send, between these points.
PC_HUES = [(100, 100), (132, 115), (160, 132), (175, 142), (190, 185), (205, 213), (230, 236), (250, 250)]


def pc_hue(hue: float) -> int:
    """A cover hue as the PC's LEDs should be sent it: reds near pink as red, teals drawn well
    toward green (they read blue on these LEDs), sky blues deeper."""
    h = hue % 360
    if h >= 348 or h <= 10:
        return 0
    for (a0, b0), (a1, b1) in zip(PC_HUES, PC_HUES[1:]):
        if a0 <= h <= a1:
            return round(b0 + (b1 - b0) * (h - a0) / (a1 - a0)) % 360
    return round(h) % 360


def pc_places(layout: dict) -> list:
    """[(zone, LED index, x, y)] for every LED the layout places."""
    import math

    out = []
    for zone, parts in (layout or {}).items():
        for part in parts or []:
            n = int(part.get("leds", 0))
            start = int(part.get("start", 0))
            for i in range(n):
                if "at" in part:
                    turn = float(part.get("turn", 0)) + int(part.get("dir", 1)) * i / max(1, n)
                    r = float(part.get("r", 0.08))
                    x = part["at"][0] + r * math.sin(2 * math.pi * turn)
                    y = part["at"][1] - r * math.cos(2 * math.pi * turn)
                else:
                    t = i / max(1, n - 1)
                    x = part["from"][0] + (part["to"][0] - part["from"][0]) * t
                    y = part["from"][1] + (part["to"][1] - part["from"][1]) * t
                out.append((str(zone), start + i, min(1.0, max(0.0, x)), min(1.0, max(0.0, y))))
    return out


def pc_leds(field, palette: list, layout: dict, dark_cover: bool, shown=None, dark_out=None, fine=None) -> dict:
    """{zone: {LED index: [r, g, b]}}: each LED the cover's colour at its place (the cover's own
    hue, no LED correction). A black place takes the nearest lit LED's colour (on a dark cover,
    whose colour is only where it is, it stays off); a white place is white."""
    import colorsys

    pixels = (field or {}).get("pixels") or []
    places = pc_places(layout)
    if not pixels or not places:
        return {}
    w = PC_WINDOW
    got, dark = {}, []
    for zone, i, x, y in places:
        w = PC_FAN_WINDOW if zone in PC_FANS else PC_WINDOW  # a fan's LEDs read finer (dots show)
        x0, x1, y0, y1 = x - w, x + w, y - w, y + w
        if zone in PC_FANS and fine:
            # Whether a fan LED lights: the cover read finer just at its place (lines and dots
            # of the art blur together at the glow's size).
            f = PC_DOT_WINDOW
            part = [p for p in fine if x - f <= p[0] < x + f and y - f <= p[1] < y + f]
        else:
            part = [p for p in pixels if x0 <= p[0] < x1 and y0 <= p[1] < y1]
        lit_share = (sum(1 for p in part if p[4] >= LEG_MIN_V or p[3] * p[4] >= LEG_MIN_CHROMA) / len(part)) if part else 0
        if lit_share < (PC_FAN_LIT if zone in PC_FANS else LEG_MIN_SHARE):
            dark.append((zone, i, x, y))
            continue
        c = map_colour(pixels, palette, x0, x1, y0, y1)
        own = [p["hue"] for p in palette if p["sat"] > 0] + list(shown or [])
        if c.get("sat") and not c.get("empty") and own and min(
                min(abs(c["hue"] - h), 360 - abs(c["hue"] - h)) for h in own) > PC_NEAR_COVER:
            # Not near any of the cover's colours (dark specks in a black cover read a deep
            # crimson): taken as black, so it takes the nearest real colour.
            dark.append((zone, i, x, y))
            continue
        if c.get("empty") or not c.get("sat"):
            rgb = [255, 255, 255]  # a white part of the cover
        else:
            # Full colour: the fans' white diffusers wash a pale colour out to white (only a
            # white or grey place is white).
            # The strip's own values for this colour (its translator): the PC's LEDs then show
            # the colour the desk does.
            # The cover's own hue at this place. The fans keep its saturation too (an orange
            # glow fading to white stays a gradient) and show no pink a cover does not have (a
            # deep crimson is red); the AIO its hue at full colour.
            hue = deep_blue(c) % 360
            # No pink a cover does not have (a deep crimson is red), on the fans and the AIO.
            if PC_PINK_FROM <= hue < 360 and not any(
                    p["sat"] > 0 and PC_PINK_FROM - 10 <= p["hue"] < 350 for p in palette):
                hue = 0
            # A cover with a pink and no red: its pink's warm end (and skin tones) as the pink.
            pinks = [p for p in palette if p["sat"] > 0 and STRIP_RED_PINK[0] <= p["hue"] < STRIP_RED_PINK[1]]
            if pinks and (hue >= 345 or hue < 25) and not any(
                    p["sat"] > 0 and (p["hue"] >= 350 or p["hue"] < 30) for p in palette):
                hue = max(pinks, key=lambda p: p["weight"])["hue"]
            # The fans full colour (their white blades wash a paler one out); the AIO keeps some
            # of the cover's paleness, as the desk's segments do (a pure mint reads dark on it).
            sat = 1.0 if zone in PC_FANS or zone == "Motherboard" else max(PC_AIO_MIN_SAT, min(100, c["sat"])) / 100
            # The LEDs' hue correction (the other lights' measured one): a teal reads blue on
            # them unless drawn toward green, a sky blue cyan unless drawn deeper.
            r, g, b = colorsys.hsv_to_rgb(pc_hue(hue) / 360, sat, 1.0)
            rgb = [round(r * 255), round(g * 255), round(b * 255)]
        got[(zone, i)] = (x, y, rgb)
    main = next((c for c in sorted(palette, key=lambda c: -c["weight"]) if c["sat"] > 0), None)
    if dark_out is not None:
        dark_out.update((zone, i) for zone, i, _x, _y in dark)
    for zone, i, x, y in dark:
        if dark_cover:
            got[(zone, i)] = (x, y, [0, 0, 0])
        elif any(v[2] != [0, 0, 0] for v in got.values()):
            near = min((v for v in got.values() if v[2] != [0, 0, 0]), key=lambda v: (v[0] - x) ** 2 + (v[1] - y) ** 2)
            got[(zone, i)] = (x, y, near[2])
        elif main is not None:
            r, g, b = colorsys.hsv_to_rgb(pc_hue(main["hue"]) / 360, 1.0, 1.0)
            got[(zone, i)] = (x, y, [round(r * 255), round(g * 255), round(b * 255)])
        else:
            got[(zone, i)] = (x, y, [255, 255, 255])
    out = {}
    for (zone, i), (_x, _y, rgb) in got.items():
        out.setdefault(zone, {})[i] = rgb
    return out


def pc_dots(leds: dict, layout: dict, dark: set, dotted: bool = False) -> None:
    """A fan partly over black art: its LEDs there off (dots and lines as the art has them). A fan
    with none of its own lit keeps the nearest colour (not left dark): on a dotted cover (mostly
    black with fine lit detail, text or stars) as every third LED, the cover's texture."""
    for zone, parts in (layout or {}).items():
        if zone not in PC_FANS:
            continue
        for part in parts or []:
            if "at" not in part:
                continue
            n, start = int(part.get("leds", 0)), int(part.get("start", 0))
            off = [start + i for i in range(n) if (zone, start + i) in dark]
            if off and n - len(off) >= PC_DOT_LIT:
                for i in off:
                    leds[zone][i] = [0, 0, 0]
            elif dotted and len(off) == n:
                for k, i in enumerate(off):
                    if k % 3:
                        leds[zone][i] = [0, 0, 0]


def pc_unmix(leds: dict, layout: dict) -> None:
    """One fan's LEDs blend in its diffuser: white beside a colour reads pink. A fan mostly white
    is all white, else its white LEDs take the nearest colour on its ring; the AIO (its fans and
    pump cap each show all its LEDs) takes no white at all while it has a colour."""
    white = [255, 255, 255]
    for zone, parts in (layout or {}).items():
        for part in parts or []:
            if "at" not in part:
                continue
            n, start = int(part.get("leds", 0)), int(part.get("start", 0))
            ring = [leds.get(zone, {}).get(start + i) for i in range(n)]
            whites = [i for i, c in enumerate(ring) if c == white]
            coloured = [i for i, c in enumerate(ring) if c and c != white and c != [0, 0, 0]]
            if not whites or not coloured:
                continue
            if zone != "ARGB_V2_2" and len(whites) >= PC_WHITE_HALF * len([c for c in ring if c and c != [0, 0, 0]]):
                for i in coloured:
                    leds[zone][start + i] = list(white)
                continue
            for i in whites:
                near = min(coloured, key=lambda j: min(abs(i - j), n - abs(i - j)))
                leds[zone][start + i] = list(ring[near])


def pc_rainbow(leds: dict, layout: dict, hues: list) -> None:
    """A rainbow cover (a prism's spectrum): the AIO and every fan the cover lights show its
    rainbow around their ring, red at the top and on round clockwise as seen (like the desk's
    between the TV's legs, left to right); a fan the cover leaves dark stays off."""
    import colorsys
    import math

    if not hues:
        return
    hues = [h % 360 for h in hues]
    for zone, parts in (layout or {}).items():
        for part in parts or []:
            if "at" not in part:
                continue
            n, start = int(part.get("leds", 0)), int(part.get("start", 0))
            mine = [leds.get(zone, {}).get(start + i) for i in range(n)]
            if zone != "ARGB_V2_2" and not any(c and c != [0, 0, 0] for c in mine):
                continue
            for i in range(n):
                # Where this LED sits round the ring (0 the top, clockwise as seen).
                turn = (float(part.get("turn", 0)) + int(part.get("dir", 1)) * i / max(1, n)) % 1.0
                at = turn * len(hues)
                a, b = hues[int(at) % len(hues)], hues[(int(at) + 1) % len(hues)]
                d = ((b - a + 180) % 360) - 180
                hue = (a + d * (at - int(at))) % 360
                r, g, b_ = colorsys.hsv_to_rgb(pc_hue(hue) / 360, 1.0, 1.0)
                leds.setdefault(zone, {})[start + i] = [round(r * 255), round(g * 255), round(b_ * 255)]


def render(artwork: bytes, folder: Path) -> dict:
    """Everything the helper needs for one cover."""
    desk_file = Desk(folder)
    desk = desk_file.read()
    palette = cover_palette(artwork)
    try:
        field = cover_map(artwork)
    except Exception as exc:
        LOG.info("cover field not read: %s", exc)
        field = None
    field = fold_warm_pixels(field, palette)
    pastel = None
    pastel_bg = None
    try:
        raw = _raw_cover_pixels(artwork)
        if pastel_cover(raw):
            pastel_bg = pastel_background(raw)
            pastel = pastel_states(palette, desk, background=pastel_bg, pixels=(field or {}).get("pixels"))
    except Exception as exc:
        LOG.info("pastel check failed: %s", exc)
    spots = None if pastel else dark_spots(palette, field, desk)
    gaps = None
    if pastel:
        states, pinned = pastel, []
    elif spots:
        states, pinned = spots
    else:
        states, pinned = strip_states(palette, field, desk)
        gaps = dark_gaps(states, field, desk, palette)
        if gaps:
            states = gaps
    if spots and states:
        # A dark cover's accents: one segment each at their place on the cover (its lower half
        # under the desk, its upper half behind the monitor), if not already lit.
        positions, upper, heights = desk["positions"], set(desk["upper"]), desk["heights"]
        for c in palette:
            if not c.get("accent") or c["sat"] <= 0:
                continue
            run = [g for g in positions if g not in heights and ((g in upper) == (c.get("y", 0.5) < 0.5))]
            if not run:
                continue
            run.sort(key=lambda g: positions[g])
            i = min(range(len(run)), key=lambda i: abs(positions[run[i]] - c["x"]))
            if run[i] < len(states) and states[run[i]][2]:
                continue  # already shown there (the cover's main spot)
            sent = strip_translate(c["hue"])
            if any(st[2] and st[1] and min(abs(st[0] - sent), 360 - abs(st[0] - sent)) <= 20 for st in states):
                continue  # already shown on the strip
            if c.get("y", 0.5) >= 0.5:
                # Under the desk the strip sits a little right of where the cover puts it (as
                # seen from the seat): this many segments further left.
                i = max(0, i - UNDER_ACCENT_SHIFT)
            g = run[i]
            if g < len(states) and not states[g][2]:
                states[g] = [strip_translate(c["hue"]), 100, STRIP_LEVEL, 0]
                pinned.append({"place": "accent", "hue": round(c["hue"])})
    if (spots or gaps) and states:
        # A dark cover lit only where its colour is: each lit segment one of the cover's own
        # colours (the nearest), never a stray hue from a few pixels.
        own = [c["hue"] for c in palette if c["sat"] > 0]
        if own and not any(c["sat"] == 0 for c in palette):
            shown = {strip_seen(st[0]) for st in states if st[2] and st[1]}
            unshown = [h for h in own if all(min(abs(h - x), 360 - abs(h - x)) > 30 for x in shown)]
            spare = unshown[0] if unshown else own[0]
            for g, st in enumerate(states):
                if st[2] and not st[1]:
                    states[g] = [strip_translate(spare), 100, st[2], st[3]]
        if own:
            for g, st in enumerate(states):
                if st[2] and st[1]:
                    seen = strip_seen(st[0])
                    near = min(own, key=lambda h: min(abs(h - seen), 360 - abs(h - seen)))
                    states[g] = [strip_translate(near), st[1], st[2], st[3]]
    rainbow = spectrum(field)
    if rainbow and states:
        drawn = spectrum_states(states, rainbow, desk)
        if drawn:
            states, gaps = drawn, drawn
            pinned = (pinned or []) + [{"place": "tvstands (rainbow)", "hue": h} for h in rainbow]
    # No pink on the strip a cover does not have: a crimson (a red stripe) the translator turns
    # pink shows as the cover's red.
    if states and not any(c["sat"] > 0 and STRIP_PINK_FROM - 10 <= c["hue"] < 350 for c in palette):
        reds = [c for c in palette if c["sat"] > 0 and (c["hue"] >= 350 or c["hue"] < 30)]
        red = strip_translate(reds[0]["hue"]) if reds else 0
        states = [[red] + list(st[1:]) if st[2] and st[1] and STRIP_PINK_FROM <= st[0] < 350 else st for st in states]
    # And the other way: a cover with a pink but no red (a raspberry title on black and white)
    # shows pink, not the red its pink's warm end rounds to.
    pinks = [c for c in palette if c["sat"] > 0 and STRIP_RED_PINK[0] <= c["hue"] < STRIP_RED_PINK[1]]
    if states and pinks and not any(c["sat"] > 0 and (c["hue"] >= 350 or c["hue"] < 30) for c in palette):
        pink = strip_translate(max(pinks, key=lambda c: c["weight"])["hue"])
        states = [[pink] + list(st[1:]) if st[2] and st[1] and (strip_seen(st[0]) >= 345 or strip_seen(st[0]) < 25)
                  else st for st in states]
    lights = {}
    if states:
        for name, rank, band, level, translator in desk_file.extras():
            if spots or gaps:
                lights[name.lower()] = {"off": "a dark cover: its colour only where it is"}
                continue
            if pastel:
                # The front light the sleeve's cream (a soft warm white), the others its colours:
                # one under the desk the outer colour, one without a place the inner.
                coloured = sorted((c for c in palette if c["sat"] > 0), key=lambda c: c["weight"])
                if rank == 1 and pastel_bg is not None:
                    hue = light_hue(pastel_bg, translator)
                    lights[name.lower()] = {"hue": hue, "sat": PASTEL_BACKGROUND_SAT, "brightness": round(100 * level)}
                elif rank == 1:
                    lights[name.lower()] = {"hue": 0, "sat": 0, "brightness": round(100 * level * FRONT_WHITE_LEVEL)}
                else:
                    c = coloured[-1] if band else coloured[0]
                    hue = light_hue(c["hue"], translator)
                    lights[name.lower()] = {"hue": hue, "sat": 100, "brightness": round(100 * level)}
                continue
            decided = light_decision(palette, field, states, desk, rank, band, level, translator)
            # Accents are the strip's (a few segments at its left): a light that would take one
            # takes the cover's main colour instead.
            main = sorted((c for c in palette if not c.get("accent") and c["sat"] > 0 and c["weight"] >= 0.2),
                          key=lambda c: -c["weight"])
            to_light = lambda h: light_hue(h, translator)
            accents = [to_light(c["hue"]) for c in palette if c.get("accent")]
            if main and decided.get("sat") and any(min(abs(decided["hue"] - h), 360 - abs(decided["hue"] - h)) <= 12 for h in accents):
                decided = {**decided, "hue": to_light(main[0]["hue"]), "sat": main[0]["sat"]}
            lights[name.lower()] = decided
    under = None
    if states and desk["positions"]:
        positions, upper, heights = desk["positions"], desk["upper"], desk["heights"]
        mid = min(positions, key=lambda seg: abs(positions[seg] - 0.5) + (seg in upper or seg in heights))
        under = states[mid][:2]
    pc = None
    try:
        conf = json.loads(desk_file.extra_file.read_text()).get("openrgb")
        if isinstance(conf, dict) and conf.get("host"):
            layout = conf.get("layout") if isinstance(conf.get("layout"), dict) else PC_LAYOUT
            # The colours the desk shows (as the cover's hues): a PC place far from all of them
            # is noise.
            shown = sorted({strip_seen(st[0]) for st in states if st[1] and st[2]})
            dark_places = set()
            try:
                fine = [(x, y, *_hsv(r, g, b)) for x, y, r, g, b in _raw_cover_pixels(artwork, PC_DOT_SIZE)]
            except Exception:
                fine = None
            leds = pc_leds(field, palette, layout, bool(spots or gaps), shown, dark_places, fine)
            pc_unmix(leds, layout)
            dotted = bool(fine) and sum(1 for p in fine if p[4] < MAP_DARK) >= PC_DOTTED_DARK * len(fine) and \
                sum(1 for p in fine if p[4] >= LEG_MIN_V) >= PC_DOTTED_LIT * len(fine)
            pc_dots(leds, layout, dark_places, dotted)
            if rainbow:
                pc_rainbow(leds, layout, list(rainbow))
            leds = {z: ({i: [round(c * PC_FAN_LEVEL) for c in rgb] for i, rgb in v.items()} if z in PC_FANS else v)
                    for z, v in leds.items()}
            leds = {z: ({i: [round(c * k) for c, k in zip(rgb, PC_BALANCE[z])] for i, rgb in v.items()} if z in PC_BALANCE else v)
                    for z, v in leds.items()}
            for zone, parts in layout.items():
                if not parts:  # listed with nothing placed: off during the glow (the logo)
                    leds[zone] = {0: [0, 0, 0]}
            pc = {z: {str(i): rgb for i, rgb in v.items()} for z, v in leds.items()} or None
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as exc:
        LOG.info("PC LEDs not mapped: %s", exc)
    return {
        "engine": ENGINE_VERSION,
        "pc": pc,
        "states": states,
        "pinned": pinned,
        "under": under,
        "palette": [{k: c[k] for k in ("hue", "sat", "weight", "x")} for c in palette],
        "lights": lights,
    }


# The server ---------------------------------------------------------------------


class Engine:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.cache = {}  # sha1 of the cover -> its render (cleared when the desk files change)
        self.desk_stamp = None

    def _stamp(self):
        out = []
        for name in ("strip-map.json", "album-lights.json"):
            try:
                out.append((self.folder / name).stat().st_mtime)
            except OSError:
                out.append(None)
        return tuple(out)

    async def handle_render(self, request: web.Request) -> web.Response:
        data = await request.read()
        if not data:
            return web.json_response({"error": "no cover"}, status=400)
        stamp = self._stamp()
        if stamp != self.desk_stamp:
            self.desk_stamp, self.cache = stamp, {}
        key = hashlib.sha1(data).hexdigest()
        if key != getattr(self, "last_key", None):
            # The cover now (also one drawn before): for checking a cover by hand.
            self.last_key = key
            try:
                (self.folder / "last-cover.img").write_bytes(data)
            except OSError:
                pass
        out = self.cache.get(key)
        if out is None:
            try:
                out = await asyncio.get_running_loop().run_in_executor(None, render, data, self.folder)
            except Exception as exc:
                LOG.exception("render failed")
                return web.json_response({"error": str(exc)}, status=500)
            if len(self.cache) > 50:
                self.cache.clear()
            self.cache[key] = out
            LOG.info("cover %s: %d colours across the strip; cover colours %s", key[:8],
                     len({(s[0], s[1]) for s in out["states"]}),
                     ", ".join(f"h{c['hue']} s{c['sat']} {round(c['weight'] * 100)}%" for c in out["palette"]))
        return web.json_response({**out, "stamp": self.stamp()})

    def stamp(self) -> str:
        """Changes with a new engine file or a changed desk file (the helper then asks again)."""
        return f"{STAMP}/{self._stamp()}"

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"engine": ENGINE_VERSION, "stamp": self.stamp()})


def _own_mtime() -> float:
    try:
        return os.stat(__file__).st_mtime
    except OSError:
        return 0.0


STAMP = f"{ENGINE_VERSION}/{_own_mtime():.0f}"  # changes with every new copy of this file


async def watch_self(started: float) -> None:
    """A new copy of this file: checked to compile, then this process becomes it."""
    while True:
        await asyncio.sleep(2)
        now = _own_mtime()
        if now == started:
            continue
        try:
            py_compile.compile(__file__, doraise=True)
        except py_compile.PyCompileError as exc:
            LOG.warning("new glow helper not loaded (it does not compile): %s", exc)
            started = now
            continue
        LOG.info("new glow helper file: reloading")
        logging.shutdown()
        os.execv(sys.executable, [sys.executable] + sys.argv)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--folder", default="~/.nowplaying-helper",
                        help="the helper's folder (strip-map.json, album-lights.json; the socket goes here)")
    args = parser.parse_args()
    folder = Path(args.folder).expanduser()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sock = folder / "glow.sock"
    try:
        sock.unlink()
    except FileNotFoundError:
        pass
    engine = Engine(folder)
    app = web.Application(client_max_size=8 * 1024 * 1024)
    app.add_routes([web.post("/render", engine.handle_render), web.get("/health", engine.handle_health)])

    async def start(app_):
        app_["watch"] = asyncio.create_task(watch_self(_own_mtime()))

    app.on_startup.append(start)
    LOG.info("Glow helper %s on %s", ENGINE_VERSION, sock)
    old = os.umask(0o077)  # the socket: this user only
    try:
        web.run_app(app, path=str(sock), print=None, access_log=None)
    finally:
        os.umask(old)


if __name__ == "__main__":
    main()
