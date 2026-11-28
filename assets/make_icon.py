"""Draws the app icon (an "arc reactor"). Only needed if you want to change it.

    pip install pillow
    python assets/make_icon.py
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).parent
CYAN = (53, 208, 255)
PALE = (205, 247, 255)
S = 1024  # drawn large, then shrunk for smooth edges


def ring(draw, radius, width, colour, start=0, extent=360):
    box = [S / 2 - radius, S / 2 - radius, S / 2 + radius, S / 2 + radius]
    draw.arc(box, start, start + extent, fill=colour, width=width)


def disc(draw, radius, colour):
    draw.ellipse([S / 2 - radius, S / 2 - radius, S / 2 + radius, S / 2 + radius], fill=colour)


def art(small: bool) -> Image.Image:
    """small=True uses fewer, thicker shapes so tiny icons stay readable."""
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    disc(ImageDraw.Draw(base), 504, (3, 14, 26, 255))

    lines = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(lines)
    if small:
        ring(d, 470, 76, CYAN)
        for i in range(3):
            ring(d, 340, 100, CYAN, -90 + i * 120 + 14, 92)
        disc(d, 160, PALE)
    else:
        ring(d, 480, 20, CYAN)
        for i in range(36):
            ring(d, 440, 30, CYAN, i * 10, 3.5)
        for i in range(3):
            ring(d, 390, 34, CYAN, -90 + i * 120 + 10, 88)
        for i in range(10):
            ring(d, 312, 92, CYAN, i * 36 + 5, 26)
        ring(d, 190, 18, PALE)
        disc(d, 128, PALE)
        for i in range(3):  # spokes from the core
            angle = math.radians(-90 + i * 120)
            d.line([(S / 2 + math.cos(angle) * 140, S / 2 + math.sin(angle) * 140),
                    (S / 2 + math.cos(angle) * 205, S / 2 + math.sin(angle) * 205)],
                   fill=PALE, width=26)

    glow = lines.filter(ImageFilter.GaussianBlur(26))
    centre = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    disc(ImageDraw.Draw(centre), 230, (*CYAN, 190))
    centre = centre.filter(ImageFilter.GaussianBlur(70))
    for layer in (centre, glow, glow, lines):
        base = Image.alpha_composite(base, layer)

    mask = Image.new("L", (S, S), 0)
    disc(ImageDraw.Draw(mask), 504, 255)
    base.putalpha(mask)
    return base


def main():
    sizes = [256, 128, 64, 48, 32, 24, 20, 16]
    images = [art(size <= 32).resize((size, size), Image.LANCZOS) for size in sizes]
    images[0].save(HERE / "jarvis.ico", sizes=[(s, s) for s in sizes],
                   append_images=images[1:])
    images[0].save(HERE / "icon.png")
    print("wrote", HERE / "jarvis.ico", "and icon.png")


if __name__ == "__main__":
    main()
