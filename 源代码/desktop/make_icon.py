#!/usr/bin/env python3
"""Generate the Spinning Mist app icon (PNG + multi-size ICO + SVG) with Pillow.

v0.6.2 mark: a single luminous, faceted five-point star on a dark rounded tech
tile (icy white -> cyan -> electric blue -> violet), with a soft glow, minimal
orbit line and a few dust motes.  No letters or text are drawn.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "assets"
OUT.mkdir(parents=True, exist_ok=True)
WEB = ROOT.parent / "llama_ccp" / "web" / "ide"
WEB.mkdir(parents=True, exist_ok=True)
S = 2048
MARGIN = 92
TILE_RADIUS = 442
STAR_CENTER = (S * 0.5, S * 0.505)
STAR_OUTER = 628.0
STAR_INNER = 258.0
STAR_POINTS = 5

DEEP_TOP = (7, 15, 28)
DEEP_BOTTOM = (13, 25, 46)


def lerp(a, b, t):
    return a + (b - a) * t


def lerp_color(c1, c2, t):
    return tuple(int(round(lerp(c1[i], c2[i], t))) for i in range(3))


def star_vertices(center, outer: float, inner: float, points: int = 5, rotation_deg: float = -90.0):
    cx, cy = center
    vertices = []
    for i in range(points * 2):
        radius = outer if i % 2 == 0 else inner
        angle = math.radians(rotation_deg + i * (180.0 / points))
        vertices.append((cx + math.cos(angle) * radius, cy + math.sin(angle) * radius))
    return vertices


def star_gradient_y(y: int) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, y / (S - 1)))
    stops = [(0.0, (236, 253, 255)), (0.28, (168, 247, 255)), (0.5, (74, 230, 255)), (0.74, (78, 160, 255)), (0.9, (112, 122, 255)), (1.0, (156, 112, 255))]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1 or i == len(stops) - 2:
            u = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
            return lerp_color(c0, c1, max(0.0, min(1.0, u)))
    return stops[-1][1]


def build_background() -> tuple[Image.Image, Image.Image]:
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        gd.line((0, y, S, y), fill=(*lerp_color(DEEP_TOP, DEEP_BOTTOM, t), 255))
    ambient = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ad = ImageDraw.Draw(ambient)
    ad.ellipse((430, 330, 1610, 1510), fill=(26, 166, 236, 72))
    ad.ellipse((1060, 930, 1860, 1720), fill=(100, 74, 232, 52))
    ambient = ambient.filter(ImageFilter.GaussianBlur(180))
    base.alpha_composite(grad)
    base.alpha_composite(ambient)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((MARGIN, MARGIN, S - MARGIN, S - MARGIN), radius=TILE_RADIUS, fill=255)
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out, mask


def render() -> Image.Image:
    cx, cy = STAR_CENTER
    base, tile_mask = build_background()

    # Minimal tech accents: two hairline orbit arcs + a handful of dust motes.
    tech = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    td = ImageDraw.Draw(tech)
    ox, oy = S * 0.5, S * 0.5
    for radius, alpha, width in ((812, 42, 5), (746, 62, 7)):
        td.ellipse((ox - radius, oy - radius, ox + radius, oy + radius), outline=(112, 212, 255, alpha), width=width)
    for angle in (-90, 30, 150):
        rad = math.radians(angle)
        px, py = ox + math.cos(rad) * 812, oy + math.sin(rad) * 812
        td.ellipse((px - 15, py - 15, px + 15, py + 15), fill=(8, 24, 42, 255), outline=(128, 232, 255, 210), width=6)
        td.ellipse((px - 5, py - 5, px + 5, py + 5), fill=(226, 252, 255, 255))
    base.alpha_composite(tech)

    vertices = star_vertices(STAR_CENTER, STAR_OUTER, STAR_INNER, STAR_POINTS, -90.0)

    # Soft outer glow behind the star.
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(vertices, fill=(78, 220, 255, 190))
    wide = glow.filter(ImageFilter.GaussianBlur(96))
    tight = glow.filter(ImageFilter.GaussianBlur(32))
    base.alpha_composite(wide)
    base.alpha_composite(tight)

    # Star fill: vertical icy-white → cyan → blue → violet gradient, clipped by star mask.
    star_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(star_mask).polygon(vertices, fill=255)
    fill = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fill)
    for y in range(S):
        fd.line((0, y, S, y), fill=(*star_gradient_y(y), 255))
    star = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    star.paste(fill, (0, 0), star_mask)

    # Facets: triangles from the centre to each edge give a cut-gem / star-metal feel.
    facet = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(facet)
    for i, vertex in enumerate(vertices):
        nxt = vertices[(i + 1) % len(vertices)]
        if i % 2 == 0:
            fdraw.polygon([(cx, cy), vertex, nxt], fill=(255, 255, 255, 30))
        else:
            fdraw.polygon([(cx, cy), vertex, nxt], fill=(12, 26, 82, 38))
    star.alpha_composite(facet)

    # Light from the upper-left: soft highlight clipped to the star.
    highlight = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hd.ellipse((cx - 540, cy - 620, cx + 80, cy - 20), fill=(255, 255, 255, 115))
    highlight = highlight.filter(ImageFilter.GaussianBlur(120))
    highlight.putalpha(Image.composite(highlight.getchannel("A"), Image.new("L", (S, S), 0), star_mask))
    star.alpha_composite(highlight)

    base.alpha_composite(star)

    # Crisp rim + inner facet lines.
    edge = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    ed.polygon(vertices, outline=(228, 253, 255, 205), width=10)
    for i, vertex in enumerate(vertices):
        if i % 2 == 0:
            ed.line((cx, cy, vertex[0], vertex[1]), fill=(245, 255, 255, 95), width=6)
        else:
            ed.line((cx, cy, vertex[0], vertex[1]), fill=(20, 40, 110, 70), width=5)
    edge = edge.filter(ImageFilter.GaussianBlur(0.6))
    base.alpha_composite(edge)

    # Core sparkle: a tiny bright cross at the centre (part of the star's shine).
    d = ImageDraw.Draw(base)
    d.ellipse((cx - 46, cy - 46, cx + 46, cy + 46), fill=(255, 255, 255, 238))
    for ang in (0, 90, 180, 270):
        rad = math.radians(ang)
        d.line((cx + math.cos(rad) * 58, cy + math.sin(rad) * 58, cx + math.cos(rad) * 136, cy + math.sin(rad) * 136), fill=(235, 254, 255, 135), width=6)

    # A few dust motes / tiny sparkle dots.
    dust = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dust)
    for i in range(18):
        ang = math.radians(i * 41 + 13)
        radius = 700 + ((i * 67) % 130)
        px, py = ox + math.cos(ang) * radius, oy + math.sin(ang) * radius
        r = 3 + (i % 3) * 2.4
        dd.ellipse((px - r, py - r, px + r, py + r), fill=(188, 242, 255, 150 if i % 2 else 105))
    for px, py, r in ((515, 516, 9), (1520, 600, 7), (1610, 1392, 8), (480, 1398, 6)):
        dd.ellipse((px - r, py - r, px + r, py + r), fill=(235, 253, 255, 220))
    base.alpha_composite(dust.filter(ImageFilter.GaussianBlur(0.7)))

    # Tile border + inner hairline.
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.rounded_rectangle((MARGIN + 6, MARGIN + 6, S - MARGIN - 6, S - MARGIN - 6), radius=TILE_RADIUS - 4, outline=(88, 190, 255, 138), width=11)
    rd.rounded_rectangle((MARGIN + 34, MARGIN + 34, S - MARGIN - 34, S - MARGIN - 34), radius=TILE_RADIUS - 32, outline=(160, 236, 255, 38), width=5)
    base.alpha_composite(rim)

    final = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    final.paste(base, (0, 0), tile_mask)
    return final


def write_svg() -> str:
    sc = 256.0 / S
    cx, cy = STAR_CENTER[0] * sc, STAR_CENTER[1] * sc
    vertices = [(x * sc, y * sc) for x, y in star_vertices(STAR_CENTER, STAR_OUTER, STAR_INNER, STAR_POINTS, -90.0)]
    pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in vertices)
    facets = []
    for i, (x, y) in enumerate(vertices):
        nx, ny = vertices[(i + 1) % len(vertices)]
        fill = "#ffffff" if i % 2 == 0 else "#0c1a52"
        opacity = "0.13" if i % 2 == 0 else "0.16"
        facets.append(f'<polygon points="{cx:.2f},{cy:.2f} {x:.2f},{y:.2f} {nx:.2f},{ny:.2f}" fill="{fill}" fill-opacity="{opacity}"/>')
    lines = []
    for i, (x, y) in enumerate(vertices):
        if i % 2 == 0:
            lines.append(f'<line x1="{cx:.2f}" y1="{cy:.2f}" x2="{x:.2f}" y2="{y:.2f}" stroke="#f4ffff" stroke-opacity="0.32" stroke-width="0.9"/>')
    dots = []
    for px, py, r in ((64, 61, 1.6), (190, 74, 1.2), (201, 177, 1.5), (56, 178, 1.1), (75, 103, 0.8), (170, 197, 0.8)):
        dots.append(f'<circle cx="{px}" cy="{py}" r="{r}" fill="#d9fbff" fill-opacity="0.7"/>')
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" role="img" aria-label="Spinning Mist">',
        "<defs>",
        '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#070f1c"/><stop offset="0.55" stop-color="#0b192c"/><stop offset="1" stop-color="#0d192e"/></linearGradient>',
        '<linearGradient id="star" x1="0.2" y1="0" x2="0.8" y2="1"><stop offset="0" stop-color="#ecfdff"/><stop offset="0.28" stop-color="#a8f7ff"/><stop offset="0.5" stop-color="#4ae6ff"/><stop offset="0.74" stop-color="#4ea0ff"/><stop offset="0.9" stop-color="#707aff"/><stop offset="1" stop-color="#9c70ff"/></linearGradient>',
        '<radialGradient id="shine" cx="0.42" cy="0.3" r="0.5"><stop offset="0" stop-color="#ffffff" stop-opacity="0.68"/><stop offset="1" stop-color="#ffffff" stop-opacity="0"/></radialGradient>',
        '<filter id="glow" x="-45%" y="-45%" width="190%" height="190%"><feGaussianBlur stdDeviation="5.2" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>',
        "</defs>",
        '<rect x="11.5" y="11.5" width="233" height="233" rx="55" fill="url(#bg)"/>',
        '<circle cx="128" cy="128" r="93" fill="none" stroke="#70d4ff" stroke-opacity="0.2" stroke-width="0.9"/>',
        '<circle cx="128" cy="128" r="101.5" fill="none" stroke="#70d4ff" stroke-opacity="0.1" stroke-width="0.7"/>',
        '<g filter="url(#glow)"><polygon id="star-mark" points="' + pts + '" fill="url(#star)" stroke="#e6feff" stroke-opacity="0.72" stroke-width="1.2" stroke-linejoin="round"/></g>',
        *facets,
        *lines,
        '<circle cx="128" cy="129.3" r="7.5" fill="url(#shine)"/>',
        '<circle cx="128" cy="129.3" r="2.4" fill="#ffffff"/>',
        *dots,
        '<rect x="11.5" y="11.5" width="233" height="233" rx="55" fill="none" stroke="#58beff" stroke-opacity="0.58" stroke-width="1.6"/>',
        "</svg>",
        "",
    ])


def main() -> None:
    master = render()
    master.resize((1024, 1024), Image.Resampling.LANCZOS).save(OUT / "icon.png")
    master.resize((512, 512), Image.Resampling.LANCZOS).save(OUT / "icon-512.png")
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]
    master.resize((256, 256), Image.Resampling.LANCZOS).save(OUT / "icon.ico", format="ICO", sizes=sizes)
    master.resize((128, 128), Image.Resampling.LANCZOS).save(OUT / "icon-128.png")
    svg = write_svg()
    (OUT / "icon.svg").write_text(svg, encoding="utf-8")
    (WEB / "icon.svg").write_text(svg, encoding="utf-8")
    (WEB / "icon-128.png").write_bytes((OUT / "icon-128.png").read_bytes())
    print("generated star icon", OUT / "icon.ico", (OUT / "icon.ico").stat().st_size, "bytes; icon.svg", len(svg), "chars")


if __name__ == "__main__":
    main()
