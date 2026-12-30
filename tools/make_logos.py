#!/usr/bin/env python3
"""Turn the DUNE logo into block characters and write logos.json.

  make_logos.py DUNE_LOGO.png [ROWS]

Needs Pillow. The board itself does not: it only reads logos.json. DUNE_LOGO.png is the
horizontal colour logo, of which only the word DUNE is used. Do not add GitHub's logo here:
its rules forbid redrawing it. Each cell holds 2x3 pixels in at most two colours.
"""
import json
import os
import sys

from PIL import Image

BLUE, ORANGE, SAND = (124, 174, 213), (242, 104, 43), (243, 160, 84)   # the logo's own colours


def block(bits):
    """The character with these of its six pixels set (1 top left, 2 top right, 4 ...)."""
    special = {0: " ", 21: "▌", 42: "▐", 63: "█"}
    return special.get(bits) or chr(0x1FB00 + bits - 1 - (bits > 21) - (bits > 42))


def mosaic(image, cols, rows, palette):
    """Rows of [character, colour, background colour or null]."""
    w, h, sub = cols * 2, rows * 3, 8
    big = image.convert("RGBA").resize((w * sub, h * sub), Image.LANCZOS).load()

    def pixel(x, y):
        votes = {}
        for i in range(sub):
            for j in range(sub):
                r, g, b, a = big[x * sub + i, y * sub + j]
                key = min(palette, key=lambda p: sum((u - v) ** 2 for u, v in zip(p, (r, g, b)))) \
                    if a > 127 else None
                votes[key] = votes.get(key, 0) + 1
        inked = {k: v for k, v in votes.items() if k}
        return max(inked, key=inked.get) if sum(inked.values()) >= sub * sub * .5 else None

    out = []
    for r in range(rows):
        line = []
        for c in range(cols):
            px = [pixel(c * 2 + i % 2, r * 3 + i // 2) for i in range(6)]
            inks = sorted({p for p in px if p}, key=lambda p: -px.count(p))
            if not inks:
                line.append([" ", None, None])
                continue
            back = inks[1] if len(inks) > 1 and None not in px else None
            bits = sum(1 << i for i, p in enumerate(px) if p and (p == inks[0] or not back))
            line.append([block(bits), bytes(inks[0]).hex(), bytes(back).hex() if back else None])
        out.append(line)
    return out


def main():
    dune = Image.open(sys.argv[1]).convert("RGBA")
    dune = dune.crop((22, 45, 919, 406))
    rows = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    cols = round(rows * 2 * dune.width / dune.height)
    out = {"dune": mosaic(dune, cols, rows, (BLUE, ORANGE, SAND))}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logos.json")
    with open(path, "w", encoding="utf-8") as f:
        rows = ",\n".join("  " + json.dumps(r, separators=(",", ":")) for r in out["dune"])
        f.write('{\n "dune": [\n' + rows + "\n ]\n}\n")


if __name__ == "__main__":
    main()
