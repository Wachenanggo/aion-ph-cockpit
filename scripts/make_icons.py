"""Generate the app's original PWA icons (no third-party or GAC artwork).

Run: python scripts/make_icons.py  (needs Pillow; the PNGs are committed).
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
BG, ACCENT, INK = (11, 17, 22), (47, 211, 197), (232, 241, 245)


def icon(size: int, maskable: bool = False) -> Image.Image:
    img = Image.new("RGB", (size, size), BG)
    d = ImageDraw.Draw(img)
    pad = size * (0.2 if maskable else 0.1)
    box = (pad, pad, size - pad, size - pad)
    w = max(2, int(size * 0.07))
    d.arc(box, start=135, end=405, fill=ACCENT, width=w)       # gauge ring
    cx = cy = size / 2
    r = (size - 2 * pad) / 2
    # lightning bolt
    bolt = [(cx + r * 0.10, cy - r * 0.55), (cx - r * 0.25, cy + r * 0.08), (cx - r * 0.02, cy + r * 0.08),
            (cx - r * 0.12, cy + r * 0.55), (cx + r * 0.25, cy - r * 0.08), (cx + r * 0.02, cy - r * 0.08)]
    d.polygon(bolt, fill=INK)
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    icon(192).save(OUT / "icon-192.png")
    icon(512).save(OUT / "icon-512.png")
    icon(512, maskable=True).save(OUT / "icon-maskable-512.png")
    icon(180).save(OUT / "apple-touch-icon.png")
    icon(48).save(OUT / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])


if __name__ == "__main__":
    main()
